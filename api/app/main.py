"""CEI-InOE Data API - Main Application."""

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager
from pathlib import Path
import logging

from app.config import settings, get_cors_origins
from app.auth import AuthenticatedPrincipal, verify_api_key, require_superuser
from shared.database import get_engine, close_engine
from app.routers import health, energy, environmental, dairy, datasources, batches, forecast, sites, solar, truck_deliveries, principals

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


def require_charalambides_site() -> None:
    if settings.active_site != "charalambides":
        raise HTTPException(status_code=404, detail="Not found")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    # Startup
    logger.info("Starting CEI-InOE Data API...")
    if not settings.api_key:
        raise RuntimeError("API_KEY environment variable is not set. The API cannot start without it.")
    try:
        get_engine()  # Initialize connection pool
        logger.info("Database connection pool initialized")
    except Exception as e:
        logger.error(f"Failed to initialize database pool: {e}")
    
    yield
    
    # Shutdown
    logger.info("Shutting down CEI-InOE Data API...")
    close_engine()
    logger.info("Database connection pool closed")


# Create FastAPI application
app = FastAPI(
    title=settings.api_title,
    description="""
CEI-InOE Data API provides RESTful access to environmental, energy, 
and dairy production data collected by the CEI-InOE platform.

## Data Types

- **Environmental**: Temperature, humidity, air quality, noise levels
- **Energy**: Hourly and daily energy consumption per datasource
- **Dairy**: Daily milk production and related metrics
- **Datasources**: Data source metadata (devices, files, APIs)
- **Batches**: Ingestion batch tracking

## Common Patterns

All list endpoints support pagination with `page` and `page_size` parameters.
Date filters use `start_date` and `end_date` parameters.
    """,
    version=settings.api_version,
    lifespan=lifespan,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
# Health router is public (no auth required)
app.include_router(health.router, tags=["Health"])

# Data routers require an API key unless otherwise noted.
app.include_router(
    energy.router, 
    prefix="/api/v1/energy", 
    tags=["Energy"],
    dependencies=[Depends(verify_api_key)],
)

app.include_router(
    environmental.router, 
    prefix="/api/v1/environmental", 
    tags=["Environmental"],
    dependencies=[Depends(verify_api_key)],
)

app.include_router(
    dairy.router, 
    prefix="/api/v1/dairy", 
    tags=["Dairy"],
    dependencies=[Depends(verify_api_key)],
)

app.include_router(
    datasources.router, 
    prefix="/api/v1/datasources", 
    tags=["Datasources"],
    dependencies=[Depends(verify_api_key)],
)

app.include_router(
    sites.router,
    prefix="/api/v1/sites",
    tags=["Sites"],
    dependencies=[Depends(require_superuser)],
)

app.include_router(
    batches.router, 
    prefix="/api/v1/batches", 
    tags=["Batches"],
    dependencies=[Depends(require_superuser)],
)

app.include_router(
    forecast.router,
    prefix="/api/v1/forecast",
    tags=["Forecast"],
    dependencies=[Depends(require_superuser)],
)

app.include_router(
    solar.router,
    prefix="/api/v1/solar",
    tags=["Solar"],
    dependencies=[Depends(verify_api_key)],
)

app.include_router(
    truck_deliveries.router,
    prefix="/api/v1/truck-deliveries",
    tags=["Truck Milk Deliveries"],
    dependencies=[Depends(require_charalambides_site)],
)

app.include_router(
    principals.router,
    prefix="/api/v1/principals",
    tags=["Principals"],
    dependencies=[Depends(require_superuser)],
)


@app.get("/truck-delivery-form", dependencies=[Depends(require_charalambides_site)])
async def serve_truck_delivery_form():
    """Serve the truck milk delivery entry form."""
    html_path = Path(__file__).parent / "templates" / "truck_delivery_form.html"
    return FileResponse(html_path, media_type="text/html")


@app.get("/truck-delivery-upload", dependencies=[Depends(require_charalambides_site)])
async def serve_truck_delivery_upload():
    """Serve the truck milk delivery upload form."""
    html_path = Path(__file__).parent / "templates" / "truck_delivery_upload.html"
    return FileResponse(html_path, media_type="text/html")


@app.get("/truck-delivery-search", dependencies=[Depends(require_charalambides_site)])
async def serve_truck_delivery_search():
    """Serve the truck milk delivery search / PDF report form."""
    html_path = Path(__file__).parent / "templates" / "truck_delivery_search.html"
    return FileResponse(html_path, media_type="text/html")


@app.get("/")
async def root():
    """Root endpoint with API information."""
    return {
        "name": settings.api_title,
        "version": settings.api_version,
        "docs": "/docs",
        "health": "/health",
    }
