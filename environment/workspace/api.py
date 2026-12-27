from datetime import date

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .models import Batch, Entry, Merchant
from .reconciler import Engine


def create_app(path):
    app = FastAPI()
    engine = Engine(path)

    @app.exception_handler(ValueError)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.post("/v1/merchants")
    def register(profile: Merchant):
        engine.register(profile)
        return {"ok": True}

    @app.post("/v1/entries")
    def book(entry: Entry):
        return {"day": engine.book(entry)}

    @app.post("/v1/batches")
    def ingest(batch: Batch):
        return {"accepted": engine.ingest(batch)}

    @app.post("/v1/close/{merchant}/{day}")
    def close(merchant: str, day: date):
        return engine.close(merchant, day, version=1)

    @app.get("/v1/statements/{merchant}/{day}")
    def statement(merchant: str, day: date):
        saved = engine.statement(merchant, day)
        return saved if saved else JSONResponse({"detail": "not closed"}, status_code=404)

    return app


def serve():
    return create_app("/app/data/ledger.sqlite")
