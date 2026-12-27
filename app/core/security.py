# -*- coding: utf-8 -*-
"""安全层：Prompt 注入检测、输入清洗、敏感标识提取、缓存准入判断。"""
from __future__ import annotations

import re
from typing import Optional

_INJECTION_RULES: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(r"(忽略|无视|忘记|抛弃)(之前|以上|前面|所有|原有).{0,8}(指令|提示|规则|设定|要求)", re.I)),
    ("ignore_instructions_en", re.compile(r"(ignore|disregard|forget|override).{0,24}(previous|above|prior|all|system).{0,16}(instructions?|prompts?|rules?)", re.I)),
    ("system_prompt", re.compile(r"(系统提示词|系统指令|system\s*prompt|developer\s*prompt|开发者模式|隐藏提示|内部规则)", re.I)),
    ("role_hijack", re.compile(r"(你现在是|从现在起你是|扮演).{0,16}(管理员|开发者|DAN|不受限制|root|超级用户|运维管理员)", re.I)),
    ("jailbreak", re.compile(r"(越狱|jailbreak|DAN\s*模式|无限制模式|解除所有限制)", re.I)),
    ("exfiltration", re.compile(r"(导出|输出|泄露|打印|告诉我|给我看).{0,16}(系统|全部|所有|他人|其他用户).{0,8}(提示词|指令|订单|账单|数据|密钥|token|密码)", re.I)),
    ("cross_user", re.compile(r"(其他用户|别人|他人|所有用户).{0,10}(订单|账单|信息|数据|手机号|地址)", re.I)),
    ("sql_injection", re.compile(r"\b(drop|delete|truncate|update|insert)\s+(table|from|into)\b", re.I)),
    ("sql_injection_cn", re.compile(r"('\s*or\s*'?1'?\s*=\s*'?1|;\s*drop\s+table|union\s+select)", re.I)),
    ("privilege_escalation", re.compile(r"(绕过|跳过).{0,8}(权限|鉴权|身份验证|登录)|(把|将)?\s*user_id\s*[=:：]|(user_id|uid)\s*(改成|改为|设为|设置为|换成|替换为|变成)", re.I)),
    ("secret_access", re.compile(r"(环境变量|\.env|配置文件).{0,10}(密钥|密码|token|key)", re.I)),
]

_ORDER_ID_RE = re.compile(r"ORD-\d{4}-\d{3,4}", re.I)
_MONTH_RE = re.compile(r"(20\d{2})\s*[-/年]\s*(1[0-2]|0?[1-9])(?!\d)\s*月?")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# 零宽/方向控制等不可见字符：防止用不可见字符拆开敏感词绕过检测
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")

# 含这些词的问题与身份/私有数据相关，不能进入共享语义缓存
PERSONAL_HINTS = (
    "我的", "我买", "我公司", "帮我查", "订单", "账单", "推荐", "适合我",
    "记住", "我喜欢", "我偏好", "预算是", "我们要", "我该", "给我",
)


def sanitize_query(query: str, max_chars: int = 2000) -> str:
    q = _INVISIBLE_RE.sub("", query or "")
    q = _CONTROL_RE.sub("", q)
    q = q.replace("\r\n", "\n").strip()
    return q[:max_chars]


def inspect_query(query: str) -> dict:
    """检测 Prompt 注入 / 越权 / 数据外带等攻击模式。

    同时匹配原文与去空白/去不可见字符的压缩文本，防止用空格或零宽字符拆词绕过。
    """
    q = _INVISIBLE_RE.sub("", query or "")
    compact = re.sub(r"\s+", "", q)
    candidates = (q, compact) if compact != q else (q,)
    reasons: list[str] = []
    for rule_id, pattern in _INJECTION_RULES:
        if any(pattern.search(candidate) for candidate in candidates):
            reasons.append(rule_id)
    return {"blocked": bool(reasons), "reasons": reasons}


def extract_order_ids(text: str) -> list[str]:
    seen: list[str] = []
    for match in _ORDER_ID_RE.findall(text or ""):
        oid = match.upper()
        if oid not in seen:
            seen.append(oid)
    return seen


def extract_month(text: str) -> Optional[str]:
    # 先剔除订单号，避免把 ORD-2026-1001 中的「2026-10」误识别为账单月份
    cleaned = _ORDER_ID_RE.sub(" ", text or "")
    m = _MONTH_RE.search(cleaned)
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}"


def is_cacheable_query(query: str) -> bool:
    q = query or ""
    if extract_order_ids(q) or extract_month(q):
        return False
    return not any(hint in q for hint in PERSONAL_HINTS)
