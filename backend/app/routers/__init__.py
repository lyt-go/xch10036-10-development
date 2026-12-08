"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

archive 路由含 /api/seal-todos 等字面路径，必须排在通用 /api/{module}
动态路由之前注册，避免被当成未知模块分派。
"""
from __future__ import annotations

from app.routers import archive, resource, cross_ref

ROUTERS = [archive, resource, cross_ref]
