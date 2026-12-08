from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.cars.router import router as cars_router
from app.core.database import SessionLocal
from app.core.errors import DomainError
from app.identity.admin_router import admin_router
from app.identity.auth_router import router as auth_router
from app.jobs.router import router as jobs_router
from app.modules.registry import validate_module_registry
from app.modules.router import router as modules_router
from app.workflow.drafts.router import router as drafts_router
from app.workflow.requests.router import router as requests_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with SessionLocal() as session:
        await validate_module_registry(session)
    yield


app = FastAPI(title="Approval workflow", version="0.1.0", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(cars_router)
app.include_router(drafts_router)
app.include_router(requests_router)
app.include_router(modules_router)
app.include_router(jobs_router)


@app.exception_handler(DomainError)
async def domain_error(request: Request, error: DomainError):
    return JSONResponse(status_code=error.status_code, content={"detail": error.message})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path.startswith(("/auth/", "/identity/")):
        errors = [
            {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
            for item in error.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"detail": errors},
            headers={"Cache-Control": "no-store"},
        )
    return await request_validation_exception_handler(request, error)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
