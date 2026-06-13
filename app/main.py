from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import agent, auth, campaigns, segments

app = FastAPI(
    title="Xeno CRM",
    version="1.0.0",
    description="AI-native Mini CRM for reaching shoppers",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["meta"])
async def health():
    return {"status": "ok", "service": "xeno-crm"}


app.include_router(auth.router)
app.include_router(segments.router)
app.include_router(campaigns.router)
app.include_router(agent.router)
