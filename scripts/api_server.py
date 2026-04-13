from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

try:
    from neo4j_rel_map import ALLOWED_REL_TYPES
except ImportError:
    from scripts.neo4j_rel_map import ALLOWED_REL_TYPES

try:
    from query_service import (
        CenterExploreParams,
        Neo4jConnConfig,
        Neo4jQueryService,
        NetworkAnalysisService,
        PathAnalysisParams,
        parse_rel_types,
        rows_to_graph,
    )
except ImportError:
    from scripts.query_service import (
        CenterExploreParams,
        Neo4jConnConfig,
        Neo4jQueryService,
        NetworkAnalysisService,
        PathAnalysisParams,
        parse_rel_types,
        rows_to_graph,
    )


def get_conn_config() -> Neo4jConnConfig:
    return Neo4jConnConfig(
        uri=os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        user=os.environ.get("NEO4J_USER", "neo4j"),
        password=os.environ.get("NEO4J_PASSWORD", ""),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_conn_config()
    if not cfg.password:
        raise RuntimeError("请先设置环境变量 NEO4J_PASSWORD。")
    service = Neo4jQueryService(cfg)
    service.verify_connectivity()
    app.state.query_service = service
    yield
    service.close()


app = FastAPI(
    title="DepressionKG Query API",
    version="1.0.0",
    description="面向前端的检索与推理 API（实体检索/关系检索/类型联合检索/路径分析/点击展开）",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
if WEB_DIR.exists():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR)), name="web")


def service() -> Neo4jQueryService:
    if hasattr(app.state, "query_service"):
        return app.state.query_service
    cfg = get_conn_config()
    if not cfg.password:
        raise HTTPException(status_code=500, detail="请先设置环境变量 NEO4J_PASSWORD。")
    qs = Neo4jQueryService(cfg)
    qs.verify_connectivity()
    app.state.query_service = qs
    return qs


def analysis_service() -> NetworkAnalysisService:
    return NetworkAnalysisService(service())


def response_payload(query_type: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    graph = rows_to_graph(rows, query_type=query_type)
    return {
        "ok": True,
        "queryType": query_type,
        "rows": rows,
        "graph": graph,
        "meta": {
            "rowCount": len(rows),
            "nodeCount": len(graph["nodes"]),
            "edgeCount": len(graph["edges"]),
        },
    }


@app.exception_handler(HTTPException)
async def http_exception_handler(_, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "ok": False,
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
            },
        },
    )


@app.exception_handler(Exception)
async def unexpected_exception_handler(_, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "ok": False,
            "error": {
                "code": "INTERNAL_ERROR",
                "message": str(exc),
            },
        },
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    try:
        service().verify_connectivity()
        return {"ok": True, "neo4j": "connected"}
    except Exception as e:
        return {"ok": False, "neo4j": "disconnected", "error": str(e)}


@app.get("/")
def home():
    index = WEB_DIR / "index.html"
    if index.exists():
        return FileResponse(str(index))
    return {"ok": True, "message": "API server running. Open /docs"}


@app.get("/api/schema")
def schema_info() -> dict[str, Any]:
    return {
        "ok": True,
        "allowedRelationTypes": sorted(ALLOWED_REL_TYPES),
    }


@app.get("/api/entity-types")
def entity_types():
    try:
        rows = service().entity_type_stats()
        return {
            "ok": True,
            "queryType": "entity-types",
            "rows": rows,
            "meta": {"rowCount": len(rows)},
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/relation-types")
def relation_types():
    try:
        rows = service().relation_type_stats()
        return {
            "ok": True,
            "queryType": "relation-types",
            "rows": rows,
            "meta": {"rowCount": len(rows)},
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/graph-overview")
def graph_overview(
    rel_types: str = "",
    keyword: str = "",
    limit: int = Query(300, ge=10, le=2000),
    include_docs: bool = False,
):
    try:
        rel_types_list = parse_rel_types(rel_types)
        rows = service().graph_overview(
            rel_types=rel_types_list,
            keyword=keyword,
            limit=limit,
            include_docs=include_docs,
        )
        return response_payload("graph-overview", rows)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/entity-search")
def entity_search(
    keyword: str = Query(..., min_length=1),
    category: str = "",
    limit: int = Query(20, ge=1, le=200),
    include_docs: bool = False,
):
    try:
        rows = service().entity_search(
            keyword=keyword,
            category=category,
            limit=limit,
            include_docs=include_docs,
        )
        return response_payload("entity-search", rows)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/relation-search")
def relation_search(
    start_keyword: str = Query(..., min_length=1),
    end_keyword: str = Query(..., min_length=1),
    rel_type: str = "",
    limit: int = Query(30, ge=1, le=200),
    include_docs: bool = False,
):
    try:
        if rel_type and rel_type not in ALLOWED_REL_TYPES:
            raise HTTPException(status_code=400, detail=f"非法关系类型: {rel_type}")
        rows = service().relation_search(
            start_keyword=start_keyword,
            end_keyword=end_keyword,
            rel_type=rel_type,
            limit=limit,
            include_docs=include_docs,
        )
        return response_payload("relation-search", rows)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/type-search")
def type_search(
    start_category: str = "",
    end_category: str = "",
    rel_type: str = "",
    start_keyword: str = "",
    end_keyword: str = "",
    limit: int = Query(50, ge=1, le=300),
    include_docs: bool = False,
):
    try:
        if rel_type and rel_type not in ALLOWED_REL_TYPES:
            raise HTTPException(status_code=400, detail=f"非法关系类型: {rel_type}")
        rows = service().type_search(
            start_category=start_category,
            end_category=end_category,
            rel_type=rel_type,
            start_keyword=start_keyword,
            end_keyword=end_keyword,
            limit=limit,
            include_docs=include_docs,
        )
        return response_payload("type-search", rows)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/path-search")
def path_search(
    start_keyword: str = Query(..., min_length=1),
    end_keyword: str = Query(..., min_length=1),
    max_hops: int = Query(4, ge=1, le=8),
    rel_types: str = "",
    limit: int = Query(10, ge=1, le=100),
):
    try:
        rel_types_list = parse_rel_types(rel_types)
        rows = service().path_search(
            start_keyword=start_keyword,
            end_keyword=end_keyword,
            max_hops=max_hops,
            rel_types=rel_types_list,
            limit=limit,
        )
        return response_payload("path-search", rows)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/neighborhood-expand")
def neighborhood_expand(
    entity_name: str = "",
    entity_id: str = "",
    max_hops: int = Query(1, ge=1, le=3),
    rel_types: str = "",
    limit: int = Query(200, ge=1, le=1000),
):
    if not entity_name and not entity_id:
        raise HTTPException(status_code=400, detail="entity_name 与 entity_id 至少提供一个。")
    try:
        rel_types_list = parse_rel_types(rel_types)
        rows = service().neighborhood_expand(
            entity_name=entity_name,
            entity_id=entity_id,
            max_hops=max_hops,
            rel_types=rel_types_list,
            limit=limit,
        )
        return response_payload("neighborhood-expand", rows)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/analysis/path")
def analysis_path(
    start_keyword: str = Query(..., min_length=1),
    end_keyword: str = Query(..., min_length=1),
    max_hops: int = Query(4, ge=1, le=8),
    rel_types: str = "",
    limit: int = Query(20, ge=1, le=500),
    mode: str = Query("shortest"),
):
    try:
        if mode not in {"shortest", "all_paths"}:
            raise HTTPException(status_code=400, detail="mode 仅支持 shortest 或 all_paths")
        payload = analysis_service().path_analysis(
            PathAnalysisParams(
                start_keyword=start_keyword,
                end_keyword=end_keyword,
                max_hops=max_hops,
                rel_types=parse_rel_types(rel_types),
                limit=limit,
                mode=mode,
            )
        )
        payload["ok"] = True
        return payload
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/analysis/center")
def analysis_center(
    center_name: str = "",
    center_id: str = "",
    max_hops: int = Query(2, ge=1, le=5),
    rel_types: str = "",
    limit: int = Query(300, ge=1, le=2000),
):
    if not center_name and not center_id:
        raise HTTPException(status_code=400, detail="center_name 与 center_id 至少提供一个。")
    try:
        payload = analysis_service().center_explore(
            CenterExploreParams(
                center_name=center_name,
                center_id=center_id,
                max_hops=max_hops,
                rel_types=parse_rel_types(rel_types),
                limit=limit,
            )
        )
        payload["ok"] = True
        return payload
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
