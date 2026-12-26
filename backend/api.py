"""HTTP API for local image compression, attestation and audit."""

from io import BytesIO
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, Path, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from web3 import Web3

from ml.prepare_data import PATCH_SIZE
from oracle.common import MAX_FILE_BYTES
from oracle.images import SSIM_SCALE

from .service import API_ERRORS, CODEC_NAMES, ApiError, public


DEFAULT_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP", "AVIF"}
MEDIA_TYPES = {"JPEG": "image/jpeg", "WebP": "image/webp", "AVIF": "image/avif"}
BYTES32 = r"^0x[0-9a-fA-F]{64}$"
ADDRESS = r"^0x[0-9a-fA-F]{40}$"
SIGNATURE = r"^0x[0-9a-fA-F]{130}$"
Identifier = Annotated[str, Path(pattern=BYTES32)]


class Jpeg85Comparison(BaseModel):
    sizeBytes: int
    measuredSsim: float
    meetsThreshold: bool
    encodings: int
    referenceRateWeiPerByte: str
    hgbStorageFeeWei: str
    jpeg85StorageFeeWei: str | None = None
    savedBytesWithHgb: int | None = None
    savedStorageFeeWeiWithHgb: str | None = None


class CompressionStatus(BaseModel):
    requestId: str
    owner: str
    status: Literal["processing", "retryable", "rejected", "registered"]
    originalSizeBytes: int
    minSsim: float
    error: dict[str, str] | None = None
    codec: str | None = None
    quality: int | None = None
    encodings: int | None = None
    predictedSsim: float | None = None
    measuredSsim: float | None = None
    predictedSizeBytes: float | None = None
    sizeBytes: int | None = None
    savedBytesVsOriginal: int | None = None
    modelVersion: str | None = None
    modelId: str | None = None
    artifactSha256: str | None = None
    validationErrorQ95: dict[str, float] | None = None
    decision: dict | None = None
    jpeg85Comparison: Jpeg85Comparison | None = None
    cid: str | None = None
    originalSha256: str | None = None
    compressedSha256: str | None = None
    modelInputHash: str | None = None
    fileId: str | None = None
    transactionHash: str | None = None
    transactionStatus: int | None = None


class ErrorEnvelope(BaseModel):
    error: dict


def uploaded_bytes(upload):
    content = upload.file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ApiError(413, "file_too_large", f"File limit is {MAX_FILE_BYTES} bytes")
    if not content:
        raise ApiError(422, "empty_file", "File must contain bytes")
    return content


def validate_image(content):
    try:
        with Image.open(BytesIO(content)) as image:
            if image.format not in IMAGE_FORMATS:
                raise ApiError(415, "unsupported_format", "Use PNG, JPEG, WebP or AVIF")
            if image.size != (PATCH_SIZE, PATCH_SIZE):
                raise ApiError(422, "unsupported_size", "Upload an image of exactly 192×192 pixels")
            if getattr(image, "n_frames", 1) != 1:
                raise ApiError(422, "multiple_frames", "Upload a single-frame image")
            image.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ApiError(422, "invalid_image", "The uploaded image could not be decoded") from None


def create_app(service, origins=DEFAULT_ORIGINS):
    app = FastAPI(title="ChainCompress API", version="1.0.0",
                  max_body_size=MAX_FILE_BYTES + 16 * 1024,
                  form_limits={"max_files": 1, "max_fields": 5, "max_part_size": 1024},
                  responses={422: {"model": ErrorEnvelope}})
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type"], expose_headers=["Location"])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse(exc.body, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        fields = [".".join(map(str, error["loc"])) for error in exc.errors()]
        error = ApiError(422, "invalid_request", "Check the request fields", fields=fields)
        return JSONResponse(error.body, status_code=error.status)

    @app.exception_handler(HTTPException)
    async def invalid_http(request: Request, exc: HTTPException):
        code = {400: "invalid_body", 413: "body_too_large"}.get(exc.status_code, "http_error")
        error = ApiError(exc.status_code, code, str(exc.detail))
        return JSONResponse(error.body, status_code=error.status, headers=exc.headers)

    async def upstream_error(request: Request, exc: Exception):
        error = ApiError(503, "dependency_unavailable", "A local blockchain, IPFS or oracle dependency is unavailable")
        return JSONResponse(error.body, status_code=error.status)

    for kind in API_ERRORS:
        app.add_exception_handler(kind, upstream_error)

    @app.get("/health")
    def health(response: Response):
        result = service.health()
        if not result["ready"]:
            response.status_code = 503
        return result

    @app.get("/model")
    def model():
        return service.model()

    @app.post("/requests", response_model=CompressionStatus, response_model_exclude_none=True,
              responses={201: {"model": CompressionStatus}, 202: {"model": CompressionStatus},
                         401: {"model": ErrorEnvelope}, 409: {"model": ErrorEnvelope},
                         413: {"model": ErrorEnvelope}, 415: {"model": ErrorEnvelope},
                         422: {"model": CompressionStatus | ErrorEnvelope},
                         503: {"model": CompressionStatus | ErrorEnvelope}})
    def submit(response: Response, image: Annotated[UploadFile, File()], owner: Annotated[str, Form(pattern=ADDRESS)],
               minSsim: Annotated[int, Form(ge=0, le=SSIM_SCALE)], nonce: Annotated[str, Form(pattern=BYTES32)],
               expiresAt: Annotated[int, Form(gt=0, le=2**64 - 1)], signature: Annotated[str, Form(pattern=SIGNATURE)]):
        if int(owner, 16) == 0 or int(nonce, 16) == 0:
            raise ApiError(422, "zero_value", "Owner and nonce must be nonzero")
        content = uploaded_bytes(image)
        validate_image(content)
        result, created = service.submit(content, Web3.to_checksum_address(owner), minSsim, nonce.lower(),
                                         expiresAt, signature)
        response.status_code = {"retryable": 503, "rejected": 422, "processing": 202}.get(
            result["status"], 201 if created else 200,
        )
        response.headers["Location"] = f"/requests/{result['requestId']}"
        return result

    @app.get("/requests/{request_id}", response_model=CompressionStatus, response_model_exclude_none=True)
    def request_status(request_id: Identifier):
        return service.get_request(request_id.lower())

    @app.get("/files/{file_id}")
    def file_record(file_id: Identifier):
        return public(service.file(Web3.to_bytes(hexstr=file_id)))

    @app.get("/files/{file_id}/content", response_class=Response)
    def download(file_id: Identifier):
        record = service.file(Web3.to_bytes(hexstr=file_id))
        content = service.kubo.get(record["cid"])
        if not service.integrity(record, content)["accepted"]:
            raise ApiError(502, "ipfs_integrity", "IPFS bytes differ from the blockchain record")
        codec = CODEC_NAMES[record["codec"]]
        return Response(content, media_type=MEDIA_TYPES[codec], headers={
            "Content-Disposition": f'attachment; filename="{file_id}.{codec.lower()}"',
            "X-Content-Type-Options": "nosniff",
        })

    @app.post("/files/{file_id}/integrity")
    def integrity(file_id: Identifier, file: Annotated[UploadFile, File()]):
        record = service.file(Web3.to_bytes(hexstr=file_id))
        return service.integrity(record, uploaded_bytes(file))

    @app.get("/events")
    def events(fromBlock: Annotated[int, Query(ge=0)] = 0, toBlock: Annotated[int | None, Query(ge=0)] = None,
               fileId: Annotated[str | None, Query(pattern=BYTES32)] = None):
        if toBlock is not None and not 0 <= toBlock - fromBlock < 500:
            raise ApiError(422, "invalid_block_range", "Choose at most 500 blocks in increasing order")
        return service.events(fromBlock, toBlock, Web3.to_bytes(hexstr=fileId) if fileId else None)

    return app
