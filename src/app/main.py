from fastapi import FastAPI

from app.drafts.router import router as drafts_router
from app.jobs.router import router as jobs_router
from app.modules.router import router as modules_router
from app.requests.router import router as requests_router

app = FastAPI(title="Approval workflow", version="0.1.0")
app.include_router(drafts_router)
app.include_router(requests_router)
app.include_router(modules_router)
app.include_router(jobs_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
