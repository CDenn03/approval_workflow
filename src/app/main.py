from fastapi import FastAPI

from app.drafts.router import router as drafts_router

app = FastAPI(title="Approval workflow", version="0.1.0")
app.include_router(drafts_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
