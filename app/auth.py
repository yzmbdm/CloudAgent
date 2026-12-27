# -*- coding: utf-8 -*-
"""演示用户与鉴权。token 仅用于本地演示，生产应接入 SSO/JWT。"""
from __future__ import annotations

from typing import Optional

from fastapi import Header, HTTPException, status

from app.data.catalog import USERS


def user_by_token(token: str) -> Optional[dict]:
    for user in USERS.values():
        if token and user["token"] == token:
            return user
    return None


def get_current_user(
    authorization: Optional[str] = Header(default=None),
) -> dict:
    """从 Authorization: Bearer <token> 解析当前登录用户。

    生产环境应校验签名 JWT/SSO 会话；这里保留同样的依赖注入边界。
    """
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    user = user_by_token(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或 token 无效",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def public_user(user: dict) -> dict:
    """返回给前端的演示用户信息（含演示 token，便于本地切换账号）。"""
    return {
        "user_id": user["user_id"],
        "name": user["name"],
        "role": user["role"],
        "company": user["company"],
        "token": user["token"],
        "color": user["color"],
    }
