import glob
import os
import time
import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.models import (
    ExportFormat,
    GenerateRequest,
    Job,
    JobStatus,
    PageResult,
    RecordingCapture,
    StartRecordingRequest,
)
from app.services.ai import ai_service
from app.services.assembler import assembler_service
from app.services.browser import recording_session
from app.services.exporter import exporter_service

router = APIRouter()

# In-memory stores
jobs_store: dict[str, Job] = {}
recordings_store: dict[str, list[RecordingCapture]] = {}

# Current recording state
_current_recording_id: str | None = None


# ---- Recording endpoints ----


@router.post("/recording/start")
async def start_recording(request: StartRecordingRequest):
    global _current_recording_id

    if recording_session.is_active:
        raise HTTPException(status_code=409, detail="Ya hay una grabación en curso")

    recording_id = str(uuid.uuid4())
    _current_recording_id = recording_id
    output_dir = os.path.join(settings.output_dir, recording_id)

    try:
        await recording_session.start(
            url=str(request.url),
            output_dir=output_dir,
        )
    except Exception as e:
        _current_recording_id = None
        raise HTTPException(status_code=500, detail=f"Error al iniciar grabación: {e}")

    return {"recording_id": recording_id, "status": "recording"}


@router.get("/recording/status")
async def recording_status():
    return {
        "active": recording_session.is_active,
        "recording_id": _current_recording_id,
        "captures": recording_session.capture_count,
    }


@router.post("/recording/capture")
async def manual_capture():
    if not recording_session.is_active:
        raise HTTPException(status_code=400, detail="No hay grabación en curso")
    await recording_session.manual_capture()
    return {"captures": recording_session.capture_count}


@router.post("/recording/stop")
async def stop_recording():
    global _current_recording_id

    if not _current_recording_id:
        raise HTTPException(status_code=400, detail="No hay grabación en curso")

    captures = await recording_session.stop()
    recording_id = _current_recording_id
    recordings_store[recording_id] = captures
    _current_recording_id = None

    return {
        "recording_id": recording_id,
        "captures": len(captures),
        "status": "stopped",
    }


# ---- Job endpoints (generate manual from recording) ----


async def run_documentation_job(job_id: str, captures: list[RecordingCapture],
                                 export_format: ExportFormat, manual_title: str):
    """Background task: analyze recorded captures with AI, assemble manual."""
    job = jobs_store[job_id]

    try:
        job.status = JobStatus.ANALYZING
        prev_title = ""
        prev_desc = ""
        total = len(captures)
        for i, capture in enumerate(captures):
            job.progress_message = f"Analizando captura {i + 1} de {total}..."
            job.progress_pct = int(5 + (i / total) * 70)
            print(f"[JOB {job_id[:8]}] Captura {i + 1}/{total}: llamando al modelo → {capture.screenshot_path}", flush=True)

            analysis = ai_service.analyze_screenshot(
                capture.screenshot_path, capture.url,
                event_type=capture.event_type,
                description=capture.description,
                previous_title=prev_title,
                previous_description=prev_desc,
            )

            print(f"[JOB {job_id[:8]}] Captura {i + 1}/{total}: respuesta recibida → keys={list(analysis.keys())}", flush=True)

            # Skip duplicate screens detected by AI
            if analysis.get("skip"):
                job.progress_message = f"Captura {i + 1} de {total} omitida (duplicada)"
                job.progress_pct = int(5 + ((i + 1) / total) * 70)
                print(f"[JOB {job_id[:8]}] Captura {i + 1}/{total}: omitida — {analysis.get('reason', '')}", flush=True)
                continue

            page_title = analysis.get("page_title", "")
            page_desc = analysis.get("description", "")

            job.pages_results.append(
                PageResult(
                    url=capture.url,
                    screenshot_path=capture.screenshot_path,
                    page_title=page_title,
                    description=page_desc,
                    instructions=analysis.get("step_by_step_instructions", []),
                    tips=analysis.get("tips", []),
                )
            )

            job.progress_pct = int(5 + ((i + 1) / total) * 70)
            job.progress_message = f"Captura {i + 1} de {total} completada: {page_title}"

            # Pass this step's context to the next analysis
            prev_title = page_title
            prev_desc = page_desc

        # Assemble HTML
        job.status = JobStatus.ASSEMBLING
        job.progress_pct = 80
        job.progress_message = "Ensamblando manual..."
        html_content = assembler_service.assemble_html(
            manual_title, job.pages_results
        )

        # Export
        job.status = JobStatus.EXPORTING
        job.progress_pct = 90
        job.progress_message = "Exportando documento..."

        job_output_dir = os.path.dirname(captures[0].screenshot_path)

        if export_format == ExportFormat.PDF:
            output_path = os.path.join(job_output_dir, "manual.pdf")
            exporter_service.export_pdf(html_content, output_path)
        else:
            output_path = os.path.join(job_output_dir, "manual.html")
            exporter_service.export_html(html_content, output_path)

        job.output_path = output_path
        job.status = JobStatus.COMPLETED
        job.progress_pct = 100
        job.progress_message = "Manual generado exitosamente."
        print(f"[JOB {job_id[:8]}] Completado → {output_path}", flush=True)

    except Exception as e:
        job.status = JobStatus.FAILED
        job.error = str(e)
        job.progress_message = f"Error: {e}"
        print(f"[JOB {job_id[:8]}] FALLO: {e}", flush=True)


@router.post("/jobs")
async def create_job(request: GenerateRequest, background_tasks: BackgroundTasks):
    captures = recordings_store.get(request.recording_id)
    if not captures:
        raise HTTPException(
            status_code=404,
            detail="Grabación no encontrada o sin capturas",
        )

    job_id = str(uuid.uuid4())
    job = Job(id=job_id, created_at=datetime.now())
    jobs_store[job_id] = job

    background_tasks.add_task(
        run_documentation_job,
        job_id,
        captures,
        request.export_format,
        request.manual_title,
    )
    return {"job_id": job_id, "status": job.status}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = jobs_store.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job no encontrado")
    return {
        "id": job.id,
        "status": job.status,
        "progress_message": job.progress_message,
        "pages_completed": len(job.pages_results),
        "output_path": job.output_path,
        "error": job.error,
    }


@router.get("/jobs/{job_id}/download")
async def download_job(job_id: str):
    job = jobs_store.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job no encontrado")
    if job.status != JobStatus.COMPLETED or not job.output_path:
        raise HTTPException(status_code=400, detail="El manual aún no está listo")

    is_pdf = job.output_path.endswith(".pdf")
    media_type = "application/pdf" if is_pdf else "text/html"
    filename = "manual.pdf" if is_pdf else "manual.html"
    return FileResponse(job.output_path, media_type=media_type, filename=filename)


# ---- Debug AI endpoint ----


@router.post("/ai/debug")
async def debug_ai():
    """Test AI provider connectivity and response with a simple text prompt."""
    from app.services.ai import _parse_response, create_ai_service

    provider_name = settings.ai_provider
    start = time.time()

    try:
        service = create_ai_service()
        elapsed_init = round(time.time() - start, 2)
    except Exception as e:
        return {
            "ok": False,
            "provider": provider_name,
            "error": f"Error al crear el cliente: {e}",
        }

    # Find any screenshot to test with, or test without image
    test_screenshots = glob.glob(os.path.join(settings.output_dir, "**", "*.png"), recursive=True)
    test_image = test_screenshots[0] if test_screenshots else None

    start = time.time()
    try:
        if test_image:
            result = service.analyze_screenshot(
                screenshot_path=test_image,
                page_url="https://test.example.com",
                event_type="manual",
                description="Prueba de conectividad con IA",
            )
        else:
            # No screenshots available — do a minimal call via the provider's own client
            result = {"info": "Sin capturas para probar. El cliente se inicializó correctamente."}

        elapsed_call = round(time.time() - start, 2)

        return {
            "ok": True,
            "provider": provider_name,
            "model": _get_model_name(),
            "base_url": _get_base_url(),
            "init_time_s": elapsed_init,
            "call_time_s": elapsed_call,
            "test_image": test_image,
            "response": result,
        }
    except Exception as e:
        elapsed_call = round(time.time() - start, 2)
        return {
            "ok": False,
            "provider": provider_name,
            "model": _get_model_name(),
            "base_url": _get_base_url(),
            "init_time_s": elapsed_init,
            "call_time_s": elapsed_call,
            "error": str(e),
        }


def _get_model_name() -> str:
    p = settings.ai_provider.lower()
    if p == "anthropic":
        return settings.claude_model
    if p == "openai":
        return settings.openai_model
    if p == "google":
        return settings.google_model
    return "unknown"


def _get_base_url() -> str:
    p = settings.ai_provider.lower()
    if p == "anthropic":
        return settings.anthropic_base_url or "(default)"
    if p == "openai":
        return settings.openai_base_url or "(default)"
    return "(default)"


# ---- Re-evaluate existing captures ----


@router.get("/recordings")
async def list_recordings():
    """List all recording folders that have screenshots on disk."""
    output_dir = settings.output_dir
    if not os.path.isdir(output_dir):
        return {"recordings": []}

    recordings = []
    for entry in sorted(os.listdir(output_dir), reverse=True):
        folder = os.path.join(output_dir, entry)
        if not os.path.isdir(folder):
            continue
        screenshots = sorted(glob.glob(os.path.join(folder, "*.png")))
        if screenshots:
            recordings.append({
                "recording_id": entry,
                "captures": len(screenshots),
                "path": folder,
            })
    return {"recordings": recordings}


@router.post("/recordings/{recording_id}/reevaluate")
async def reevaluate_recording(
    recording_id: str,
    background_tasks: BackgroundTasks,
    export_format: ExportFormat = ExportFormat.PDF,
    manual_title: str = "Manual de Usuario",
):
    """Re-evaluate an existing recording from disk screenshots."""
    folder = os.path.join(settings.output_dir, recording_id)
    if not os.path.isdir(folder):
        raise HTTPException(status_code=404, detail="Grabación no encontrada en disco")

    screenshots = sorted(glob.glob(os.path.join(folder, "*.png")))
    if not screenshots:
        raise HTTPException(status_code=400, detail="No hay capturas en esta grabación")

    # Rebuild captures from the files on disk
    captures = []
    for path in screenshots:
        captures.append(
            RecordingCapture(
                screenshot_path=path,
                event_type="manual",
                description="Reevaluación de captura existente",
                url=recording_id,
                timestamp=datetime.fromtimestamp(os.path.getmtime(path)),
            )
        )

    # Also update the in-memory store so the job can reference it
    recordings_store[recording_id] = captures

    job_id = str(uuid.uuid4())
    job = Job(id=job_id, created_at=datetime.now())
    jobs_store[job_id] = job

    background_tasks.add_task(
        run_documentation_job, job_id, captures, export_format, manual_title
    )

    return {
        "job_id": job_id,
        "recording_id": recording_id,
        "captures": len(captures),
        "status": job.status,
    }
