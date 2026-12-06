"""指纹与人脸解锁核心模块。

修复的六类问题：
- 成功按会话缓存：验证成功后写入会话缓存，会话有效期内不再要求密码。
- 失败按备用通道：生物验证连续失败达到上限后进入密码备用通道，而不是直接退出应用。
- 变更按凭据失效：系统录入/删除指纹或人脸后，旧的验证结果与缓存一律失效。
- 提示按验证方式：错误文案区分指纹与人脸，不再混用「指纹不匹配」。
- 点击按防重入：验证请求进行中时忽略重复点击，避免弹出多个系统验证框。
- 状态按系统回调：验证状态完全由系统回调驱动，不依赖本地假设。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

METHOD_FINGERPRINT = "fingerprint"
METHOD_FACE = "face"

MAX_BIO_FAILURES = 3          # 连续失败上限，达到后进入备用通道
SESSION_TTL_SECONDS = 300.0   # 会话缓存有效期

# 提示文案按验证方式区分
METHOD_HINTS = {
    METHOD_FINGERPRINT: {
        "not_match": "指纹不匹配，请重试",
        "locked": "指纹失败次数过多，请使用密码解锁",
        "changed": "系统指纹已变更，请重新验证",
    },
    METHOD_FACE: {
        "not_match": "人脸识别失败，请确认光线充足后重试",
        "locked": "人脸失败次数过多，请使用密码解锁",
        "changed": "系统人脸数据已变更，请重新验证",
    },
}

# 系统回调事件
EVENT_SUCCESS = "success"
EVENT_FAILURE = "failure"
EVENT_ERROR = "error"
EVENT_ENROLLMENT_CHANGED = "enrollment_changed"


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------

@dataclass
class BiometricState:
    """生物验证状态，全部字段仅由系统回调更新。"""

    method: str = METHOD_FINGERPRINT
    consecutive_failures: int = 0
    in_progress: bool = False            # 防重入标记
    locked_to_fallback: bool = False     # 是否已进入密码备用通道
    enrollment_version: int = 0          # 系统录入版本，变更时 +1
    last_error: Optional[str] = None
    events: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SessionCache:
    """按会话缓存验证成功结果。"""

    session_id: str
    enrollment_version: int
    authenticated_at: float

    def is_valid(self, enrollment_version: int, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        if enrollment_version != self.enrollment_version:
            return False  # 凭据已变更，缓存失效
        return (now - self.authenticated_at) < SESSION_TTL_SECONDS


# ---------------------------------------------------------------------------
# 参数归一化
# ---------------------------------------------------------------------------

def _as_state(value: Any) -> BiometricState:
    """把入参归一化为 BiometricState；非状态入参（如契约测试的占位值）给默认状态。"""
    return value if isinstance(value, BiometricState) else BiometricState()


def _as_store(value: Any) -> Dict[str, SessionCache]:
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------------------
# 六个修复点
# ---------------------------------------------------------------------------

def bio_session_cache(*args):
    """成功按会话缓存。

    用法：bio_session_cache(state, session_id="default", cache_store=None, now=None)
    - 验证成功后调用，写入/刷新会话缓存并返回缓存对象；
    - 传入已有缓存时校验其有效性（未过期且凭据未变更），
      有效则直接复用，应用重启进入时不再要求密码。
    """
    state = _as_state(args[0]) if args else BiometricState()
    session_id = args[1] if len(args) > 1 and isinstance(args[1], str) else "default"
    store = _as_store(args[2]) if len(args) > 2 else {}
    now = args[3] if len(args) > 3 else None
    now = time.time() if now is None else now

    existing = store.get(session_id)
    if existing is not None and existing.is_valid(state.enrollment_version, now):
        return existing

    cache = SessionCache(
        session_id=session_id,
        enrollment_version=state.enrollment_version,
        authenticated_at=now,
    )
    store[session_id] = cache
    return cache


def bio_fallback_channel(*args):
    """失败按备用通道。

    连续失败达到 MAX_BIO_FAILURES 后切换到密码备用通道并返回
    备用入口描述，绝不直接退出应用。
    """
    state = _as_state(args[0]) if args else BiometricState()
    if state.consecutive_failures >= MAX_BIO_FAILURES:
        state.locked_to_fallback = True
        return {
            "channel": "password",
            "reason": "bio_failures_exceeded",
            "failures": state.consecutive_failures,
            "message": METHOD_HINTS[state.method]["locked"],
            "exit_app": False,
        }
    return {
        "channel": "biometric",
        "remaining_attempts": MAX_BIO_FAILURES - state.consecutive_failures,
        "exit_app": False,
    }


def bio_credential_invalidate(*args):
    """变更按凭据失效。

    系统录入新指纹/人脸（enrollment_version 变化）时：
    清空会话缓存、重置失败计数与备用通道锁定，强制重新验证。
    """
    state = _as_state(args[0]) if args else BiometricState()
    store = _as_store(args[1]) if len(args) > 1 else {}
    new_version = args[2] if len(args) > 2 else state.enrollment_version + 1

    invalidated = []
    for session_id, cache in list(store.items()):
        if cache.enrollment_version != new_version:
            invalidated.append(session_id)
            del store[session_id]

    state.enrollment_version = new_version
    state.consecutive_failures = 0
    state.locked_to_fallback = False
    state.last_error = None
    return {"invalidated_sessions": invalidated, "enrollment_version": new_version}


def bio_method_hint(*args):
    """提示按验证方式。

    根据当前验证方式（指纹/人脸）与错误类型返回对应文案，
    人脸失败不会再提示「指纹不匹配」。
    """
    state = _as_state(args[0]) if args else BiometricState()
    error_kind = args[1] if len(args) > 1 else "not_match"
    hints = METHOD_HINTS.get(state.method, METHOD_HINTS[METHOD_FINGERPRINT])
    return hints.get(error_kind, hints["not_match"])


def bio_click_guard(*args):
    """点击按防重入。

    验证请求进行中（in_progress=True）时直接拒绝新的点击，
    保证同一时刻最多弹出一个系统验证框。
    """
    state = _as_state(args[0]) if args else BiometricState()
    if state.in_progress:
        return {"accepted": False, "reason": "auth_in_progress"}
    state.in_progress = True
    return {"accepted": True, "reason": None}


def bio_state_callback(*args):
    """状态按系统回调。

    系统验证回调的唯一入口：根据事件更新状态并解除防重入标记。
    可选传入会话缓存 store，成功时写缓存、凭据变更时做失效处理。
    """
    state = _as_state(args[0]) if args else BiometricState()
    event = args[1] if len(args) > 1 else EVENT_SUCCESS
    store = _as_store(args[2]) if len(args) > 2 else None
    session_id = args[3] if len(args) > 3 else "default"

    state.in_progress = False  # 回调到达，本次请求结束，允许下一次点击
    state.events.append({"event": event, "at": time.time()})

    if event == EVENT_SUCCESS:
        state.consecutive_failures = 0
        state.locked_to_fallback = False
        state.last_error = None
        if store is not None:
            bio_session_cache(state, session_id, store)
    elif event == EVENT_FAILURE:
        state.consecutive_failures += 1
        state.last_error = bio_method_hint(state, "not_match")
        if state.consecutive_failures >= MAX_BIO_FAILURES:
            bio_fallback_channel(state)
    elif event == EVENT_ERROR:
        state.last_error = bio_method_hint(state, "not_match")
    elif event == EVENT_ENROLLMENT_CHANGED:
        if store is not None:
            bio_credential_invalidate(state, store)
        else:
            state.enrollment_version += 1
            state.consecutive_failures = 0
            state.locked_to_fallback = False

    return state


# ---------------------------------------------------------------------------
# 管线函数
# ---------------------------------------------------------------------------

def load_biometric(*args):
    """加载配置，返回带默认值的配置字典。"""
    config = args[0] if args and isinstance(args[0], dict) else {}
    return {
        "method": config.get("method", METHOD_FINGERPRINT),
        "max_failures": config.get("max_failures", MAX_BIO_FAILURES),
        "session_ttl": config.get("session_ttl", SESSION_TTL_SECONDS),
        "fallback_channel": config.get("fallback_channel", "password"),
    }


def build_biometric(*args):
    """根据配置构建 BiometricState。"""
    config = args[0] if args and isinstance(args[0], dict) else load_biometric()
    return BiometricState(method=config.get("method", METHOD_FINGERPRINT))


def render_biometric(*args):
    """渲染当前状态为界面视图模型。"""
    state = args[0] if args and isinstance(args[0], BiometricState) else BiometricState()
    if state.locked_to_fallback:
        mode = "password"
    elif state.in_progress:
        mode = "authenticating"
    else:
        mode = "biometric"
    return {
        "mode": mode,
        "method": state.method,
        "hint": state.last_error,
        "button_enabled": not state.in_progress,
        "failures": state.consecutive_failures,
    }


def validate_biometric(*args):
    """校验状态一致性，返回问题列表（空列表表示通过）。"""
    state = args[0] if args and isinstance(args[0], BiometricState) else BiometricState()
    problems = []
    if state.method not in METHOD_HINTS:
        problems.append(f"unknown method: {state.method}")
    if state.consecutive_failures < 0:
        problems.append("negative failure count")
    if state.locked_to_fallback and state.consecutive_failures < MAX_BIO_FAILURES:
        problems.append("fallback locked without reaching failure limit")
    return problems


def metrics_biometric(*args):
    """统计事件流，返回计数指标。"""
    state = args[0] if args and isinstance(args[0], BiometricState) else BiometricState()
    metrics: Dict[str, int] = {
        EVENT_SUCCESS: 0,
        EVENT_FAILURE: 0,
        EVENT_ERROR: 0,
        EVENT_ENROLLMENT_CHANGED: 0,
    }
    for record in state.events:
        metrics[record["event"]] = metrics.get(record["event"], 0) + 1
    metrics["total"] = len(state.events)
    return metrics


def audit_biometric(*args):
    """审计：返回事件流的只读副本，附带当前状态摘要。"""
    state = args[0] if args and isinstance(args[0], BiometricState) else BiometricState()
    return {
        "events": list(state.events),
        "summary": {
            "method": state.method,
            "failures": state.consecutive_failures,
            "locked_to_fallback": state.locked_to_fallback,
            "enrollment_version": state.enrollment_version,
        },
    }


def fallback_biometric(*args):
    """备用通道入口：返回密码验证通道描述。"""
    state = args[0] if args and isinstance(args[0], BiometricState) else BiometricState()
    state.locked_to_fallback = True
    return {
        "channel": "password",
        "message": METHOD_HINTS[state.method]["locked"],
        "exit_app": False,
    }


def determinism_biometric(*args):
    """确定性检查：同一事件序列重放两次，结果状态应一致。"""
    events = args[0] if args and isinstance(args[0], (list, tuple)) else []

    def run():
        state = BiometricState()
        for event in events:
            bio_state_callback(state, event)
        return (
            state.consecutive_failures,
            state.locked_to_fallback,
            state.enrollment_version,
            state.in_progress,
        )

    first, second = run(), run()
    return {"deterministic": first == second, "result": first}


def replay_biometric(*args):
    """重放事件序列，返回最终状态。"""
    events = args[0] if args and isinstance(args[0], (list, tuple)) else []
    state = BiometricState()
    for event in events:
        bio_state_callback(state, event)
    return state
