from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from jose import JWTError

from shared.security import verify_user_token

client = httpx.AsyncClient(timeout=60.0)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await client.aclose()

AUTH_URL = os.getenv("AUTH_SERVICE_URL", "http://auth_service:8001")
BANKING_URL = os.getenv("BANKING_SERVICE_URL", "http://banking_service:8002")
ASSISTANT_URL = os.getenv("ASSISTANT_SERVICE_URL", "http://assistant_service:8003")

PUBLIC_PREFIXES = ("/auth", "/health", "/docs", "/openapi.json", "/redoc")


def _is_public(path: str) -> bool:
    if path in ("/health", "/openapi.json", "/docs", "/redoc"):
        return True
    for p in PUBLIC_PREFIXES:
        if p == "/auth" and path.startswith("/auth"):
            return True
    return path.startswith("/docs") or path.startswith("/redoc")


def _filter_headers(request: Request) -> dict[str, str]:
    skip = {"host", "content-length", "connection"}
    out: dict[str, str] = {}
    for k, v in request.headers.items():
        if k.lower() in skip:
            continue
        out[k] = v
    return out


app = FastAPI(title="API Gateway", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def jwt_middleware(request: Request, call_next):
    path = request.url.path.rstrip("/") or "/"
    if request.method == "OPTIONS":
        return await call_next(request)
    if _is_public(path):
        return await call_next(request)
    try:
        verify_user_token(request.headers.get("Authorization"))
    except JWTError:
        return JSONResponse({"detail": "Invalid or missing token"}, status_code=401)
    return await call_next(request)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "gateway"}


async def _proxy(base: str, path: str, request: Request) -> Response:
    url = f"{base.rstrip('/')}/{path}"
    body = await request.body()
    r = await client.request(
        request.method,
        url,
        content=body if body else None,
        headers=_filter_headers(request),
        params=request.query_params,
    )
    ct = r.headers.get("content-type")
    return Response(content=r.content, status_code=r.status_code, media_type=ct)


@app.api_route("/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_auth(path: str, request: Request):
    return await _proxy(AUTH_URL, f"auth/{path}", request)


@app.api_route("/banking/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_banking(path: str, request: Request):
    return await _proxy(BANKING_URL, path, request)


@app.api_route("/assistant/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_assistant(path: str, request: Request):
    return await _proxy(ASSISTANT_URL, path, request)
