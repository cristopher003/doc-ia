from datetime import datetime
from enum import Enum

from pydantic import BaseModel, HttpUrl


class AuthConfig(BaseModel):
    login_url: str
    username_selector: str
    password_selector: str
    submit_selector: str
    username: str
    password: str


class ExportFormat(str, Enum):
    PDF = "pdf"
    HTML = "html"


class RecordingCapture(BaseModel):
    """A screenshot captured during manual recording."""
    screenshot_path: str
    event_type: str  # "load", "click", "modal", "select_change"
    description: str  # "Click en 'Generar Reporte'"
    url: str
    timestamp: datetime


class StartRecordingRequest(BaseModel):
    url: HttpUrl
    auth: AuthConfig | None = None


class GenerateRequest(BaseModel):
    recording_id: str
    export_format: ExportFormat = ExportFormat.PDF
    manual_title: str = "Manual de Usuario"


class JobStatus(str, Enum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    ASSEMBLING = "assembling"
    EXPORTING = "exporting"
    COMPLETED = "completed"
    FAILED = "failed"


class PageResult(BaseModel):
    url: str
    screenshot_path: str
    page_title: str = ""
    description: str = ""
    instructions: list[str] = []
    tips: list[str] = []


class Job(BaseModel):
    id: str
    status: JobStatus = JobStatus.PENDING
    progress_message: str = ""
    progress_pct: int = 0
    pages_results: list[PageResult] = []
    output_path: str | None = None
    created_at: datetime
    error: str | None = None
