from fastapi import FastAPI
from ocr_loader.ocr_router import router

app = FastAPI()
app.include_router(router)
