import json
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import APIConnectionError, APIError, RateLimitError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import DataError, OperationalError

from app.api import (
    admin,
    auth,
    chat,
    class_results,
    courses,
    documents,
    flashcards,
    jobs,
    learn,
    lti,
    model_selection,
    module_editing,
    module_exports,
    modules,
    moodle,
    moodle_account,
    review_sets,
    studies,
    study_files,
    videos,
)
from app.auth.rate_limit import limiter, user_or_address
from app.config import Settings, settings
from app.db import database_ready
from app.jobs.queue import start_worker, stop_worker
from app.llm.catalog import GatewayUnavailable
from app.llm.gateway import is_billing_error
from app.logging_config import configure_app_logging
from app.middleware import (
    BodySizeLimitMiddleware,
    ConcurrencyLimitMiddleware,
    RequestLogMiddleware,
    SecurityHeadersMiddleware,
)

configure_app_logging()
logger = logging.getLogger("app.rate_limit")
gateway_logger = logging.getLogger("app.gateway")
database_logger = logging.getLogger("app.database")
readiness_logger = logging.getLogger("app.readiness")


async def _rate_limited(request: Request, exc: RateLimitExceeded):
    # A refused request is either an attack or a client bug, and both are worth a line.
    # %r on the path: it is client text, and a newline in it must not start a fake line.
    logger.warning("rate_limited path=%r key=%s limit=%s", request.url.path, user_or_address(request), exc.detail)
    return _rate_limit_exceeded_handler(request, exc)


async def _invalid_request(request: Request, exc: RequestValidationError):
    # Without the submitted value, which FastAPI repeats by default: half an emoji (a lone surrogate) or NaN
    # in it cannot be written as JSON, and the refusal itself became a 500. ASCII, for one in a field's name.
    errors = [{k: v for k, v in error.items() if k != "input"} for error in exc.errors()]
    return Response(json.dumps({"detail": jsonable_encoder(errors)}), status_code=422, media_type="application/json")


async def _invalid_data(request: Request, exc: DataError | UnicodeEncodeError):
    # The exception can contain submitted values in its SQL parameters.
    database_logger.warning("invalid_data path=%r error=%s", request.url.path, type(getattr(exc, "orig", exc)).__name__)
    return JSONResponse(
        status_code=422,
        content={"detail": "Dữ liệu có ký tự hoặc số mà hệ thống không thể lưu."},
    )


async def _deadlock(request: Request, exc: OperationalError):
    # Deleting a course while something is being made in it: each waits for a row the other holds, and
    # PostgreSQL undoes one of them whole, so asking again is safe.
    if getattr(exc.orig, "sqlstate", None) != "40P01":
        raise exc
    database_logger.warning("deadlock path=%r", request.url.path)
    return JSONResponse(
        status_code=409, content={"detail": "Nội dung này đang được thay đổi ở nơi khác. Hãy thử lại sau giây lát."},
    )


async def _provider_error(request: Request, exc: APIError):
    gateway_logger.warning(
        "provider_error path=%r error=%s status=%s", request.url.path, type(exc).__name__,
        getattr(exc, "status_code", None),
    )
    if isinstance(exc, APIConnectionError) or (isinstance(exc, RateLimitError) and not is_billing_error(exc)):
        detail = "Nhà cung cấp mô hình đang quá tải hoặc chưa trả lời, vui lòng thử lại sau ít phút."
    else:
        detail = "Dịch vụ AI hiện không khả dụng. Vui lòng thử lại sau hoặc báo cho quản trị viên."
    return JSONResponse(status_code=503, content={"detail": detail})


async def _gateway_unavailable(request: Request, exc: GatewayUnavailable):
    # Không đưa chi tiết lỗi của httpx ra client: nó chứa địa chỉ nội bộ của gateway.
    gateway_logger.warning("gateway_unavailable path=%r error=%s", request.url.path, exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "Gateway mô hình chưa sẵn sàng, vui lòng thử lại sau ít phút."},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Jobs run here only without a separate worker process (app/jobs/worker.py).
    if settings.run_job_worker:
        start_worker()
    yield
    if settings.run_job_worker:
        stop_worker()


HEALTH_PATHS = frozenset({"/health", "/ready"})
_UUID = "[0-9a-fA-F-]{36}"
_UPLOAD_CONTENT_PATH = re.compile(rf"/(documents/{_UUID}|studies/{_UUID}/files/{_UUID})/content")


def _is_upload(scope) -> bool:
    """PUT of a document's or a study reference file's content, the file itself: each has its own limit."""
    return scope["method"] == "PUT" and _UPLOAD_CONTENT_PATH.fullmatch(scope["path"]) is not None


def create_app(app_settings: Settings = settings) -> FastAPI:
    production = app_settings.environment == "production"
    # The API description lists every route and parameter: a map for an attacker and
    # no use to a user, so only development publishes it.
    api = FastAPI(
        title="AI Microlearning LMS",
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    api.state.limiter = limiter
    api.add_exception_handler(RateLimitExceeded, _rate_limited)
    api.add_exception_handler(GatewayUnavailable, _gateway_unavailable)
    api.add_exception_handler(RequestValidationError, _invalid_request)
    api.add_exception_handler(DataError, _invalid_data)
    # Half a surrogate pair is refused by the driver, before PostgreSQL sees it.
    api.add_exception_handler(UnicodeEncodeError, _invalid_data)
    api.add_exception_handler(OperationalError, _deadlock)
    api.add_exception_handler(APIError, _provider_error)

    # The last one added is the outermost, so the headers also reach the 413 that the
    # size limit answers on its own.
    api.add_middleware(BodySizeLimitMiddleware, max_bytes=app_settings.max_request_body_bytes, exempt=_is_upload)
    api.add_middleware(ConcurrencyLimitMiddleware, max_concurrent=app_settings.api_max_concurrent_requests,
                       queue_timeout=app_settings.api_queue_timeout_seconds, exempt_paths=HEALTH_PATHS,
                       max_streams=app_settings.chat_max_streams,
                       max_waiting=app_settings.api_max_waiting_requests)
    api.add_middleware(SecurityHeadersMiddleware, production=production)
    # Outermost, so its seconds include the wait for a slot. Text logs keep uvicorn's own request line instead.
    api.add_middleware(RequestLogMiddleware, log=app_settings.log_format == "json", quiet_paths=HEALTH_PATHS)

    api.include_router(auth.router)
    api.include_router(admin.router)
    api.include_router(courses.router)
    api.include_router(class_results.router)
    api.include_router(documents.router)
    api.include_router(modules.router)
    api.include_router(module_exports.router)
    api.include_router(module_editing.router)
    api.include_router(flashcards.router)
    api.include_router(review_sets.router)
    api.include_router(videos.router)
    api.include_router(learn.router)
    api.include_router(moodle.router)
    api.include_router(moodle_account.router)
    api.include_router(chat.router)
    api.include_router(jobs.router)
    api.include_router(model_selection.router)
    api.include_router(studies.router)
    api.include_router(study_files.router)
    api.include_router(lti.router)

    @api.get("/health")
    def health():
        """The process answers. For the container health check: failing it restarts the task."""
        return {"status": "ok"}

    @api.get("/ready")
    def ready():
        """The task can serve: for the load balancer, which stops sending it requests while this fails.

        Only the database, which almost every request needs. Valkey has an in-memory fallback, and
        the gateway, the embedder and Jev are shared by every task: one of them down would take
        all tasks out of the load balancer, including for the requests that do not need it."""
        if not database_ready():
            readiness_logger.warning("not_ready reason=database")
            return JSONResponse(status_code=503, content={"status": "unavailable", "database": "down"})
        return {"status": "ok", "database": "ok"}

    return api


app = create_app()
