"""feishu-new-topic 自测（FakeCtx，无需 pytest）。

跑法：
    ~/.hermes/hermes-agent/venv/bin/python ~/.hermes/plugins/feishu-new-topic/tests/test_plugin.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeState:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


class FakeCtx:
    def __init__(self):
        self.hooks = {}
        self.state = FakeState()
        self.platform_handlers = []

    def register_hook(self, name, cb):
        self.hooks[name] = cb

    def register_platform_handler(self, platform, factory):
        self.platform_handlers.append((platform, factory))

    def register_command(self, *a, **kw):
        raise AssertionError("not used")


class Platform:
    def __init__(self, value):
        self.value = value


class FakeSource:
    def __init__(self, thread_id=None, chat_type="dm", message_id="om_in"):
        self.platform = Platform("feishu")
        self.chat_id = "oc_test"
        self.chat_type = chat_type
        self.thread_id = thread_id
        self.profile = None
        self.message_id = message_id


class FakeEvent:
    def __init__(self, text, source=None, message_id="om_in"):
        self.text = text
        self.source = source or FakeSource()
        self.message_id = message_id


class FakeData:
    def __init__(self, thread_id="omt_new001", message_id="om_placeholder"):
        self.thread_id = thread_id
        self.message_id = message_id


class FakeResponse:
    def __init__(self, data=None, code=0, msg="ok"):
        self.data = data
        self.code = code
        self.msg = msg

    def success(self):
        return self.code == 0


class FakeMessageAPI:
    def __init__(self, owner):
        self.owner = owner

    def reply(self, request):
        self.owner.calls.append(("reply", request))
        if self.owner.fail:
            raise RuntimeError("boom")
        return FakeResponse(FakeData(thread_id=self.owner.thread_id,
                                     message_id=self.owner.placeholder_id))

    def delete(self, request):
        self.owner.calls.append(("delete", request))
        return FakeResponse(FakeData())


class FakeIM:
    def __init__(self, owner):
        self.v1 = type("V1", (), {})()
        self.v1.message = FakeMessageAPI(owner)


class FakeClient:
    def __init__(self, owner):
        self.im = FakeIM(owner)


class FakeAdapter:
    def __init__(self, thread_id="omt_new001", fail=False, placeholder_id="om_placeholder",
                 platform="feishu"):
        self.calls = []
        self.thread_id = thread_id
        self.fail = fail
        self.placeholder_id = placeholder_id
        self.platform = Platform(platform)
        self._client = FakeClient(self)

    # 用请求元组模拟 SDK 的构建器，避免测试依赖 lark_oapi
    def _build_reply_message_body(self, *, content, msg_type, reply_in_thread, uuid_value):
        return {"content": content, "msg_type": msg_type, "reply_in_thread": reply_in_thread}

    def _build_reply_message_request(self, message_id, body):
        return {"message_id": message_id, "body": body}

    async def _run_blocking(self, fn, request):
        await asyncio.sleep(0)  # 模拟真实 I/O：让出事件循环，并发才会交叠
        return fn(request)


class FakeGateway:
    def __init__(self, adapter):
        self.adapters = {Platform("feishu"): adapter}
        self.authorized = True
        # 从「收到消息的那个 bot」发货：默认就是同一个 adapter
        self.delivery_adapter = adapter

    def _adapters_for_profile(self, profile):
        return self.adapters

    def _delivery_adapter_for(self, source):
        return self.delivery_adapter

    def _is_user_authorized_for_source(self, source):
        return self.authorized


# --------------------------------------------------------------------------- #
# Harness
# --------------------------------------------------------------------------- #
def build(adapter=None, gateway=None):
    import importlib

    mod = importlib.import_module("__init__")
    importlib.reload(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    adapter = adapter or FakeAdapter()
    gateway = gateway or FakeGateway(adapter)
    hook = ctx.hooks["pre_gateway_dispatch"]
    return mod, ctx, adapter, gateway, hook


def run(hook, event, gateway):
    return asyncio.run(hook(event=event, gateway=gateway))


CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def _req_parts(request):
    """兼容两种请求形态：SDK 对象（真实路径）或 FakeAdapter 的 dict（回退路径）。"""
    if isinstance(request, dict):
        return request.get("message_id"), request.get("body", {})
    body = getattr(request, "request_body", None)
    return getattr(request, "message_id", None), body


def _reply_in_thread(body):
    return body.get("reply_in_thread") if isinstance(body, dict) else getattr(body, "reply_in_thread", None)


def _content_text(body):
    raw = body.get("content") if isinstance(body, dict) else getattr(body, "content", "")
    try:
        return json.loads(raw or "{}").get("text", "")
    except (TypeError, ValueError):
        return ""


@case
def triggers_and_strips():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("#new 帮我核一下这张报价单")
    result = run(hook, event, gateway)
    assert result == {"action": "rewrite", "text": "帮我核一下这张报价单"}, result
    assert event.source.thread_id == "omt_new001", event.source.thread_id
    kinds = [c[0] for c in adapter.calls]
    assert kinds == ["reply", "delete"], kinds
    message_id, body = _req_parts(adapter.calls[0][1])
    assert message_id == "om_in", message_id
    assert _reply_in_thread(body) is True, body
    assert _content_text(body) == "·", body


@case
def fullwidth_trigger():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("＃ｎｅｗ　全角也行")
    result = run(hook, event, gateway)
    assert result == {"action": "rewrite", "text": "全角也行"}, result
    assert event.source.thread_id == "omt_new001"


@case
def plain_text_ignored():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("普通消息，不动")
    assert run(hook, event, gateway) is None
    assert adapter.calls == []
    assert event.source.thread_id is None


@case
def hash_alone_is_ordinary_text():
    """单个 # 不再触发：Markdown 标题、代码注释、shebang 都原样走，不需要任何转义。"""
    mod, ctx, adapter, gateway, hook = build()
    for text in ("# 这是字面标题", "## 二级标题", "# 注释", "#!/bin/bash", "# new 带空格的标题"):
        event = FakeEvent(text)
        assert run(hook, event, gateway) is None, text
    assert adapter.calls == []


@case
def marker_needs_word_boundary():
    """#new 后面必须跟空格或到此为止；#newx / #news 不算。"""
    mod, ctx, adapter, gateway, hook = build()
    for text in ("#newx 标题", "#news 今天", "#newtopic"):
        event = FakeEvent(text)
        assert run(hook, event, gateway) is None, text
    assert adapter.calls == []


@case
def marker_alone_opens_topic():
    """只发 #new 也开话题（正文为空 → 用占位文本）。"""
    mod, ctx, adapter, gateway, hook = build()
    for text in ("#new", "#new  ", "#NEW"):
        event = FakeEvent(text)
        result = run(hook, event, gateway)
        assert event.source.thread_id == "omt_new001", text
        assert "新话题" in result["text"], (text, result)


@case
def inside_topic_degrades():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("#new 话题里再来一条", source=FakeSource(thread_id="omt_old"))
    result = run(hook, event, gateway)
    assert result["action"] == "rewrite"
    assert result["text"].startswith("话题里再来一条")
    assert "只在主聊天生效" in result["text"]
    assert adapter.calls == []
    assert event.source.thread_id == "omt_old"


@case
def failure_degrades():
    mod, ctx, adapter, gateway, hook = build(adapter=FakeAdapter(fail=True))
    event = FakeEvent("#new 会失败的")
    result = run(hook, event, gateway)
    assert result["action"] == "rewrite"
    assert "开新话题失败" in result["text"]
    assert event.source.thread_id is None


@case
def duplicate_message_reuses_topic():
    mod, ctx, adapter, gateway, hook = build()
    first = FakeEvent("#new 同一条", message_id="om_dup")
    run(hook, first, gateway)
    calls_after_first = len(adapter.calls)
    second = FakeEvent("#new 同一条", message_id="om_dup")
    result = run(hook, second, gateway)
    assert result == {"action": "rewrite", "text": "同一条"}
    assert second.source.thread_id == "omt_new001"
    assert len(adapter.calls) == calls_after_first, "重复投递不该再建话题"


@case
def unauthorized_user_ignored():
    mod, ctx, adapter, gateway, hook = build()
    gateway.authorized = False
    event = FakeEvent("#new 陌生人")
    assert run(hook, event, gateway) is None
    assert adapter.calls == []


class _GatewayWithoutAuthProbe:
    """网关没有授权探针（旧版/非标准网关）—— 插件必须 fail closed，不能先写飞书。"""

    def __init__(self, adapter):
        self.adapters = {Platform("feishu"): adapter}

    def _adapters_for_profile(self, profile):
        return self.adapters


@case
def missing_auth_probe_fails_closed():
    mod, ctx, adapter, gateway, hook = build()
    gateway = _GatewayWithoutAuthProbe(adapter)
    event = FakeEvent("#new 没有授权探针")
    assert run(hook, event, gateway) is None
    assert adapter.calls == [], adapter.calls
    assert event.source.thread_id is None


@case
def delivery_adapter_beats_profile_adapter():
    """多 profile：必须用「收到这条消息的 bot」，不能用运行 profile 自己的 bot。"""
    mod, ctx, receiving, gateway, hook = build()
    other = FakeAdapter(thread_id="omt_from_wrong_bot")
    gateway.adapters = {Platform("feishu"): other}      # 运行 profile 自己的 bot
    gateway.delivery_adapter = receiving                # 实际收到消息的 bot
    event = FakeEvent("#new 多 profile")
    result = run(hook, event, gateway)
    assert result["text"] == "多 profile"
    assert [c[0] for c in receiving.calls] == ["reply", "delete"], receiving.calls
    assert other.calls == [], other.calls
    assert event.source.thread_id == receiving.thread_id


@case
def concurrent_duplicates_open_one_topic():
    """同一条消息并发投递：只允许建一条话题。"""
    mod, ctx, adapter, gateway, hook = build()
    events = [
        FakeEvent("#new 并发", source=FakeSource(message_id="om_same"), message_id="om_same"),
        FakeEvent("#new 并发", source=FakeSource(message_id="om_same"), message_id="om_same"),
    ]

    async def both():
        return await asyncio.gather(*[hook(event=e, gateway=gateway) for e in events])

    results = asyncio.run(both())
    assert [c[0] for c in adapter.calls] == ["reply", "delete"], adapter.calls
    assert [r["text"] for r in results] == ["并发", "并发"]
    assert {e.source.thread_id for e in events} == {adapter.thread_id}


@case
def missing_delivery_resolver_degrades():
    """网关没有 delivery 解析器（host 隔离/旧内核）：降级，不猜 bot、不写飞书。"""
    mod, ctx, adapter, gateway, hook = build()

    class _NoDelivery(FakeGateway):
        _delivery_adapter_for = None

    event = FakeEvent("#new 没有解析器")
    result = run(hook, event, _NoDelivery(adapter))
    assert adapter.calls == [], adapter.calls
    assert "失败" in result["text"], result


@case
def voice_phrase_with_content():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("开启一个新话题 帮我核一下这张报价单")
    result = run(hook, event, gateway)
    assert result == {"action": "rewrite", "text": "帮我核一下这张报价单"}, result
    assert event.source.thread_id == "omt_new001"


@case
def voice_phrase_asr_tolerant():
    mod, ctx, adapter, gateway, hook = build()
    for text in (
        "开启 一个 新话题，帮我核一下",
        "开启一个新的话题：帮我核一下",
        "开始一个新话题。帮我核一下",
        "新开一个话题帮我核一下",
    ):
        event = FakeEvent(text)
        result = run(hook, event, gateway)
        assert result == {"action": "rewrite", "text": "帮我核一下"}, (text, result)


@case
def voice_phrase_alone_opens_topic():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("开启一个新话题。")
    result = run(hook, event, gateway)
    assert event.source.thread_id == "omt_new001"
    assert "新话题" in result["text"], result


@case
def voice_phrase_inside_body_not_trigger():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("刚才说要开启一个新话题，你怎么看")
    assert run(hook, event, gateway) is None
    assert adapter.calls == []


@case
def markdown_doc_paste_untouched():
    mod, ctx, adapter, gateway, hook = build()
    event = FakeEvent("# 报价单核对\n\n- 单价对不上\n- 数量少 2 件\n- 运费没算")
    assert run(hook, event, gateway) is None
    assert adapter.calls == []
    assert event.source.thread_id is None


@case
def long_body_opens_topic():
    """没有长度限制：#new 开头的长文（含换行/序号）一样开话题，不需要任何例外规则。"""
    mod, ctx, adapter, gateway, hook = build()
    body = "帮我核这份长清单\n1. 第一条\n2. 第二条\n3. 第三条\n4. 第四条"
    event = FakeEvent("#new " + body)
    result = run(hook, event, gateway)
    assert event.source.thread_id == "omt_new001"
    assert result["text"] == body, result


# --------------------------------------------------------------------------- #
# 文本批处理旁路（官方 feishu 插件迁移后引入）
# --------------------------------------------------------------------------- #
class FakeBatchingAdapter:
    """复刻官方适配器的文本批处理：合并文本、把锚点漂到最后一条消息。"""

    def __init__(self):
        self.platform = Platform("feishu")
        self.dispatched = []          # 真正进管线的 event
        self._pending_text_batches = {}
        self._chat_locks = {}
        self.dispatch_delay = 0.0     # 用例可调大，制造 admission 挂起窗口
        self._next_thread = 0

    def _text_batch_key(self, event):
        return f"batch:{event.source.chat_id}"

    def _enqueue_text_event(self, event):
        """照抄官方合并语义：text 追加换行拼接，message_id 漂到最后一条。"""
        key = self._text_batch_key(event)
        existing = self._pending_text_batches.get(key)
        if existing is None:
            self._pending_text_batches[key] = event
            return
        existing.text = f"{existing.text}\n{event.text}"
        existing.message_id = event.message_id
        existing.source.message_id = event.message_id

    def _flush_text_batch_now(self, key):
        """官方 base 的形态：同步方法，pop 后返回 awaitable（不是 async def）。"""
        event = self._pending_text_batches.pop(key, None)
        return self._dispatch_text_batch(event) if event is not None else asyncio.sleep(0)

    async def _dispatch_text_batch(self, event):
        await self._handle_message_with_guards(event)

    async def _handle_message_with_guards(self, event):
        """复刻官方：per-chat lock + 一点 await（admission / busy-burst 会挂起）。"""
        async with self._get_chat_lock(event.source.chat_id):
            await asyncio.sleep(self.dispatch_delay)
            self.dispatched.append(event)

    def _get_chat_lock(self, chat_id):
        return self._chat_locks.setdefault(chat_id, asyncio.Lock())

    async def handle_message(self, event):  # 兜底路径
        self.dispatched.append(event)

    async def _dispatch_inbound_event(self, event):
        """官方逻辑：非命令的文本一律进批处理。"""
        if event.text.startswith("/"):
            await self._handle_message_with_guards(event)
            return
        self._enqueue_text_event(event)

    async def _flush_all(self):
        for key in list(self._pending_text_batches):
            await self._flush_text_batch_now(key)


def _install_bypass(mod, adapter):
    """走 register() 注册的平台 handler 工厂，装到 Fake 适配器上。"""
    ctx = FakeCtx()
    mod.register(ctx)
    factories = [f for p, f in ctx.platform_handlers if p == "feishu"]
    assert factories, "register() 没有注册 feishu 平台 handler"
    factories[0](None, adapter)


@case
def batching_bypass_registered():
    """register() 必须注册 feishu 平台 handler（旁路靠它挂上去）。"""
    mod, ctx, adapter, gateway, hook = build()
    assert [p for p, _ in ctx.platform_handlers] == ["feishu"], ctx.platform_handlers


@case
def two_triggers_not_merged():
    """连发两条 #new：各开各的话题，第二条不被吞成第一条的正文。"""
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)

    first = FakeEvent("#new 第一件事", message_id="om_1")
    second = FakeEvent("#new 第二件事", message_id="om_2")
    asyncio.run(batcher._dispatch_inbound_event(first))
    asyncio.run(batcher._dispatch_inbound_event(second))
    asyncio.run(batcher._flush_all())

    texts = [e.text for e in batcher.dispatched]
    assert texts == ["#new 第一件事", "#new 第二件事"], texts
    # 两条都保留自己的锚点，没有被合并漂移
    assert [e.message_id for e in batcher.dispatched] == ["om_1", "om_2"]


@case
def ordinary_text_still_batches():
    """普通消息照旧走批处理：旁路不能改变非触发词的行为。"""
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)

    asyncio.run(batcher._dispatch_inbound_event(FakeEvent("普通消息一", message_id="om_a")))
    asyncio.run(batcher._dispatch_inbound_event(FakeEvent("普通消息二", message_id="om_b")))
    assert batcher.dispatched == [], "普通消息不该被旁路提前投递"
    asyncio.run(batcher._flush_all())
    assert len(batcher.dispatched) == 1, batcher.dispatched
    assert batcher.dispatched[0].text == "普通消息一\n普通消息二"


@case
def trigger_flushes_pending_ordinary_message():
    """#new 前面攒着的普通消息要先发掉，顺序不能被 #new 抢到前面。"""
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)

    asyncio.run(batcher._dispatch_inbound_event(FakeEvent("先说这句", message_id="om_first")))
    asyncio.run(batcher._dispatch_inbound_event(FakeEvent("#new 接着开话题", message_id="om_second")))

    texts = [e.text for e in batcher.dispatched]
    assert texts == ["先说这句", "#new 接着开话题"], texts
    assert batcher._pending_text_batches == {}, "触发词不该留在批处理里"


@case
def voice_trigger_also_bypasses():
    """语音短语触发同样要绕开批处理。"""
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)

    asyncio.run(batcher._dispatch_inbound_event(FakeEvent("开启一个新话题 核一下报价", message_id="om_v")))
    assert len(batcher.dispatched) == 1, batcher.dispatched
    assert batcher.dispatched[0].text == "开启一个新话题 核一下报价"


@case
def bypass_install_is_idempotent():
    """重复安装不重复包装（gateway 重载会再跑一次工厂）。"""
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)
    first = type(batcher)._dispatch_inbound_event
    _install_bypass(mod, batcher)
    assert type(batcher)._dispatch_inbound_event is first, "不该包装第二次"


@case
def bypass_skipped_without_dispatch_seam():
    """适配器没有 _dispatch_inbound_event（旧形态）：跳过安装，不炸。"""
    mod, ctx, adapter, gateway, hook = build()

    class _Bare:
        pass

    bare = _Bare()
    _install_bypass(mod, bare)  # 不应抛异常
    assert not hasattr(bare, "_dispatch_inbound_event")


@case
def concurrent_triggers_keep_order():
    """两个 #new 并发到达（真实入站每条独立成 task）：处理顺序不能倒置。

    修复前：flush 与直投非原子，后到的那个看到批次已被 pop 走就直接直投、抢先拿到
    chat lock，实测顺序是 ['普通消息N', '#new B', '#new A']。
    """
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    batcher.dispatch_delay = 0.05
    _install_bypass(mod, batcher)

    async def drive():
        await batcher._dispatch_inbound_event(FakeEvent("普通消息N", message_id="om_n"))
        await asyncio.gather(
            batcher._dispatch_inbound_event(FakeEvent("#new A", message_id="om_a")),
            batcher._dispatch_inbound_event(FakeEvent("#new B", message_id="om_b")),
        )

    asyncio.run(drive())
    texts = [e.text for e in batcher.dispatched]
    assert texts == ["普通消息N", "#new A", "#new B"], texts
    assert batcher._pending_text_batches == {}


@case
def trigger_with_media_stays_batched():
    """caption 恰好是 #new 的图片消息：交回适配器走媒体批处理，不抽走。

    抽走会让前面几张还在媒体批次里的图落进旧会话，而用户要的是「图 + 这句 #new」
    整体进新话题。
    """
    mod, ctx, adapter, gateway, hook = build()
    batcher = FakeBatchingAdapter()
    _install_bypass(mod, batcher)

    event = FakeEvent("#new 看这三张图", message_id="om_pic")
    event.media_urls = ["/tmp/a.png"]
    asyncio.run(batcher._dispatch_inbound_event(event))

    assert batcher.dispatched == [], "带媒体的触发词不该被旁路抽走"
    assert len(batcher._pending_text_batches) == 1, batcher._pending_text_batches


def main():
    failures = 0
    for fn in CASES:
        try:
            fn()
            print(f"PASS  {fn.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"FAIL  {fn.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"ERROR {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
