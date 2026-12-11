from typing import Optional
import os
import time
import logging
from pathlib import Path
from fastapi.responses import JSONResponse
from .database import create_db_and_tables, get_db
from .incidents.models import IncidentRecord
from .telemetry import router as telemetry_router, record_internal_event
from app.telemetry_report import router as telemetry_report_router
from .rag.agent_routes import router as agent_router
from .rag.chat_routes import router as chat_router
from .rfp_routes import router as rfp_router


env_file = Path(__file__).resolve().parents[3] / ".env.local"

if env_file.exists():
    for line in env_file.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
from .users.routes import router as users_router
from .profiles.routes import router as profiles_router
from .auth.routes import router as auth_router
from .incidents.routes import router as incidents_router
from .tasks import router as tasks_router
from .auth.supabase_dependencies import require_permission
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from .inventory.routes import router as inventory_router
from .ordering.routes import router as ordering_router
from .public_intake import router as public_intake_router
from .rag.routes import router as knowledge_router
from services.reporting.routes import router as reporting_router

from .crud import (
    create_supplier,
    delete_supplier,
    get_supplier,
    get_suppliers,
    update_supplier_rate,
    update_supplier_status,
)
from .models import Supplier, SupplierCreate, SupplierStatus

app = FastAPI(title="Brasaland Supplier Directory API")
app.include_router(telemetry_report_router)
app.include_router(reporting_router)
app.include_router(tasks_router)
app.include_router(agent_router)
app.include_router(chat_router)
app.include_router(rfp_router)
logger = logging.getLogger("api.timing")

@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    start = time.perf_counter()
    route_template = None
    try:
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        route = request.scope.get("route")
        route_template = getattr(route, "path", "unmatched_route")
        status_code = response.status_code

        logger.info(
            "%s %s → %s | %.1fms",
            request.method,
            route_template,
            status_code,
            duration_ms,
        )
        properties = {
            "route_template": route_template,
            "method": request.method,
            "status_code": status_code,
            "duration_ms": duration_ms,
            "response_size_bucket": "unknown",
            "client_type": "api",
        }
        if status_code >= 500:
            record_internal_event(
                "api_request_failed",
                None,
                {
                    "route_template": route_template,
                    "method": request.method,
                    "status_code": status_code,
                    "error_code": f"http_{status_code}",
                    "dependency": "api",
                },
            )
        else:
            record_internal_event("api_request_completed", None, properties)
        return response
    except Exception as exc:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        route = request.scope.get("route")
        route_template = getattr(route, "path", request.url.path)
        record_internal_event(
            "api_request_failed",
            None,
            {
                "route_template": route_template,
                "method": request.method,
                "status_code": 500,
                "error_code": type(exc).__name__,
                "dependency": "api",
            },
        )
        raise
create_db_and_tables()
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
):
    errors = []

    for error in exc.errors():
        field = error["loc"][-1]

        errors.append(
            {
                "field": field,
                "message": error["msg"],
            }
        )

    return JSONResponse(
        status_code=400,
        content={"errors": errors},
    )
app.include_router(users_router)
app.include_router(profiles_router)
app.include_router(auth_router)
app.include_router(incidents_router)
app.include_router(inventory_router)
app.include_router(ordering_router)
app.include_router(public_intake_router)
app.include_router(knowledge_router)
app.include_router(telemetry_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://brasaland.site",
        "https://www.brasaland.site",
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class RateUpdate(BaseModel):
    rate_per_unit: float = Field(gt=0)


class StatusUpdate(BaseModel):
    status: SupplierStatus


@app.get("/")
def root():
    return {"message": "Brasaland Supplier Directory API"}


@app.post("/suppliers", response_model=Supplier, status_code=201)
def register_supplier(
    supplier: SupplierCreate,
    current_user=Depends(require_permission("suppliers")),
):
    return create_supplier(supplier.model_dump())


@app.get("/suppliers", response_model=list[Supplier])
def list_suppliers(
    country: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    current_user=Depends(require_permission("suppliers")),
):
    return get_suppliers(country=country, category=category)


@app.get("/suppliers/{supplier_id}", response_model=Supplier)
def supplier_detail(
    supplier_id: int,
    current_user=Depends(require_permission("suppliers")),
):
    supplier = get_supplier(supplier_id)

    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")

    return supplier


@app.patch("/suppliers/{supplier_id}/rate", response_model=Supplier)
def change_supplier_rate(
    supplier_id: int,
    data: RateUpdate,
    current_user=Depends(require_permission("suppliers")),
):
    supplier = update_supplier_rate(
        supplier_id,
        data.rate_per_unit,
    )

    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")

    return supplier


@app.patch("/suppliers/{supplier_id}/status", response_model=Supplier)
def change_supplier_status(
    supplier_id: int,
    data: StatusUpdate,
    current_user=Depends(require_permission("suppliers")),
):
    supplier = update_supplier_status(
        supplier_id,
        data.status.value,
    )

    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")

    return supplier


@app.delete("/suppliers/{supplier_id}", status_code=204)
def remove_supplier(
    supplier_id: int,
    current_user=Depends(require_permission("suppliers")),
):
    deleted = delete_supplier(supplier_id)

    if not deleted:
        raise HTTPException(status_code=404, detail="Supplier not found")

    return None
