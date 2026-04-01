import base64
import json
import re
from abc import ABC, abstractmethod

from app.config import settings

ANALYSIS_PROMPT = """Eres un redactor técnico experto creando un manual de usuario claro y amigable.

Analiza esta captura de pantalla de la página web en: {url}
Contexto de la captura: {event_context}
{previous_context}

Responde en formato JSON con la siguiente estructura:
{{
  "page_title": "título descriptivo para esta página/vista/modal",
  "description": "Descripción narrativa de lo que el usuario ve en pantalla y para qué sirve esta sección. No listes campos de forma mecánica; en su lugar, explica el propósito de la pantalla y guía al usuario sobre qué debe hacer aquí y por qué.",
  "step_by_step_instructions": [
    "Paso 1: Instrucción clara, explicando no solo QUÉ hacer sino PARA QUÉ sirve cada acción",
    "Paso 2: ..."
  ],
  "tips": ["Consejos prácticos, advertencias o recomendaciones útiles para el usuario"]
}}

REGLAS CRÍTICAS SOBRE REDUNDANCIA:
1. Si esta captura muestra la MISMA pantalla que el paso anterior (misma vista, mismo formulario, mismo modal), responde con:
   {{"skip": true, "reason": "Pantalla idéntica al paso anterior"}}
   NO generes contenido duplicado. Solo genera contenido nuevo si hay un cambio visible real (un mensaje nuevo, un modal que se abrió, datos diferentes, etc.).
2. NO repitas información ya descrita en pasos anteriores. Si un formulario ya fue descrito, no lo describas de nuevo. Enfócate SOLO en lo que es nuevo o diferente.

REGLAS DE ESTILO — SÉ DESCRIPTIVO, NO MECÁNICO:
3. NO hagas listas secas de campos como "Campo Nombre: tipo texto, Campo Email: tipo texto". En su lugar, describe la experiencia del usuario de forma natural: "En este formulario deberá completar los datos personales del cliente, incluyendo su nombre completo, correo electrónico de contacto y número de teléfono. Los campos marcados con asterisco (*) son obligatorios."
4. Cuando describas un formulario, agrupa los campos por su propósito y explica qué información se espera en cada sección, como lo haría un compañero de trabajo explicándote el sistema.
5. Para MODALES o DIÁLOGOS: describe su propósito, qué información solicita, y qué sucede al confirmar o cancelar. Menciona los nombres exactos de los botones.
6. Para MENSAJES DE ÉXITO o ERROR: transcribe el mensaje exacto y relaciónalo con la acción que lo provocó (ej: "Al guardar el registro, el sistema confirma con el mensaje: '...'").
7. Para TABLAS o GRILLAS: describe qué información presenta la tabla y cómo puede usarla el usuario, no solo las columnas.
8. Para COMBOS/DROPDOWNS abiertos: menciona las opciones disponibles dentro del contexto de uso.

Usa los nombres exactos de botones, campos y etiquetas tal como aparecen en pantalla.
Escribe en español, con un tono claro, amigable y orientado al usuario final (no técnico).
Responde SOLO con el JSON, sin texto adicional."""


INTERACTION_PROMPT = """Eres un redactor técnico creando un manual de usuario claro y amigable.

Esta captura muestra el resultado de una interacción del usuario en la página: {url}

Acción realizada: {action}
Tipo de interacción: {interaction_type}
Detalle: {detail}

Analiza lo que se muestra después de esta interacción y describe de forma narrativa qué ocurrió y qué debe hacer el usuario a continuación.

Responde en formato JSON:
{{
  "description": "Descripción narrativa de qué ocurrió tras la acción y qué significa para el usuario (2-3 oraciones)",
  "instructions": [
    "Paso 1: Instrucción clara explicando qué hacer y para qué",
    "Paso 2: ..."
  ]
}}

NO hagas listas mecánicas de campos. Describe la experiencia de forma natural y orientada al usuario.
Usa los nombres exactos de botones, campos y opciones visibles.
Escribe en español, tono claro y no técnico.
Responde SOLO con el JSON, sin texto adicional."""


EVENT_LABELS = {
    "load": "Carga de página",
    "click": "Después de un click",
    "modal": "Se abrió un modal/diálogo",
    "message": "Apareció un mensaje/notificación",
    "dropdown": "Se abrió un panel desplegable",
    "select_change": "Se seleccionó una opción",
    "input_change": "Se modificó un campo",
    "form_submit": "Se envió un formulario",
    "manual": "Captura manual del usuario",
}


def _encode_image(path: str) -> str:
    with open(path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode("utf-8")


def _build_prompts(page_url, event_type, description, previous_title, previous_description):
    """Build the analysis prompt text from event metadata."""
    context_parts = []
    if event_type:
        context_parts.append(EVENT_LABELS.get(event_type, event_type))
    if description:
        context_parts.append(description)
    event_context = " — ".join(context_parts) if context_parts else "Captura general"

    if previous_title or previous_description:
        previous_context = (
            f"PASO ANTERIOR: \"{previous_title}\" — {previous_description}\n"
            "No repitas esta información. Describe solo lo NUEVO o lo que CAMBIÓ."
        )
    else:
        previous_context = "Esta es la primera captura de la secuencia."

    return ANALYSIS_PROMPT.format(
        url=page_url,
        event_context=event_context,
        previous_context=previous_context,
    )


def _extract_text(response, provider: str) -> str:
    """Safely extract text content from any provider's response object."""
    try:
        if provider == "anthropic":
            if response.content and len(response.content) > 0:
                return response.content[0].text or ""
        elif provider == "openai":
            if response.choices and len(response.choices) > 0:
                return response.choices[0].message.content or ""
        elif provider == "google":
            return response.text or ""
    except (AttributeError, IndexError, TypeError):
        pass
    return ""


def _parse_response(text: str) -> dict:
    """Parse AI response, handling potential JSON issues."""
    if not text:
        return {
            "page_title": "Página",
            "description": "Respuesta vacía del modelo de IA.",
            "step_by_step_instructions": [],
            "tips": [],
        }
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    return {
        "page_title": "Página",
        "description": text[:500],
        "step_by_step_instructions": [],
        "tips": [],
    }


# ---------------------------------------------------------------------------
# Provider base class
# ---------------------------------------------------------------------------

class BaseAIProvider(ABC):
    @abstractmethod
    def analyze_screenshot(self, screenshot_path: str, page_url: str,
                           event_type: str = "", description: str = "",
                           previous_title: str = "", previous_description: str = "") -> dict:
        ...

    @abstractmethod
    def analyze_interaction(self, screenshot_path: str, page_url: str,
                            element_description: str, interaction_type: str,
                            detail: str) -> dict:
        ...


# ---------------------------------------------------------------------------
# Anthropic (Claude)
# ---------------------------------------------------------------------------

class AnthropicProvider(BaseAIProvider):
    def __init__(self):
        import anthropic
        kwargs = {"api_key": settings.anthropic_api_key}
        if settings.anthropic_base_url:
            kwargs["base_url"] = settings.anthropic_base_url
        self.client = anthropic.Anthropic(**kwargs)
        self.model = settings.claude_model

    def analyze_screenshot(self, screenshot_path, page_url,
                           event_type="", description="",
                           previous_title="", previous_description=""):
        image_data = _encode_image(screenshot_path)
        prompt_text = _build_prompts(page_url, event_type, description,
                                     previous_title, previous_description)

        message = self.client.messages.create(
            model=self.model,
            max_tokens=4096,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_data}},
                    {"type": "text", "text": prompt_text},
                ],
            }],
        )
        return _parse_response(_extract_text(message, "anthropic"))

    def analyze_interaction(self, screenshot_path, page_url,
                            element_description, interaction_type, detail):
        image_data = _encode_image(screenshot_path)
        prompt = INTERACTION_PROMPT.format(
            url=page_url, action=element_description,
            interaction_type=interaction_type, detail=detail,
        )

        message = self.client.messages.create(
            model=self.model,
            max_tokens=2048,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_data}},
                    {"type": "text", "text": prompt},
                ],
            }],
        )
        return _parse_response(_extract_text(message, "anthropic"))


# ---------------------------------------------------------------------------
# OpenAI (GPT-4o)
# ---------------------------------------------------------------------------

class OpenAIProvider(BaseAIProvider):
    def __init__(self):
        from openai import OpenAI
        kwargs = {"api_key": settings.openai_api_key}
        if settings.openai_base_url:
            kwargs["base_url"] = settings.openai_base_url
        self.client = OpenAI(**kwargs)
        self.model = settings.openai_model

    def _call(self, image_data: str, prompt_text: str, max_tokens: int) -> dict:
        response = self.client.chat.completions.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_data}"}},
                    {"type": "text", "text": prompt_text},
                ],
            }],
        )
        return _parse_response(_extract_text(response, "openai"))

    def analyze_screenshot(self, screenshot_path, page_url,
                           event_type="", description="",
                           previous_title="", previous_description=""):
        image_data = _encode_image(screenshot_path)
        prompt_text = _build_prompts(page_url, event_type, description,
                                     previous_title, previous_description)
        return self._call(image_data, prompt_text, 4096)

    def analyze_interaction(self, screenshot_path, page_url,
                            element_description, interaction_type, detail):
        image_data = _encode_image(screenshot_path)
        prompt = INTERACTION_PROMPT.format(
            url=page_url, action=element_description,
            interaction_type=interaction_type, detail=detail,
        )
        return self._call(image_data, prompt, 2048)


# ---------------------------------------------------------------------------
# Google (Gemini)
# ---------------------------------------------------------------------------

class GoogleProvider(BaseAIProvider):
    def __init__(self):
        from google import genai
        self.client = genai.Client(api_key=settings.google_api_key)
        self.model = settings.google_model

    def _call(self, screenshot_path: str, prompt_text: str) -> dict:
        from google.genai import types

        with open(screenshot_path, "rb") as f:
            image_bytes = f.read()

        response = self.client.models.generate_content(
            model=self.model,
            contents=[
                types.Content(parts=[
                    types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
                    types.Part.from_text(text=prompt_text),
                ]),
            ],
        )
        return _parse_response(_extract_text(response, "google"))

    def analyze_screenshot(self, screenshot_path, page_url,
                           event_type="", description="",
                           previous_title="", previous_description=""):
        prompt_text = _build_prompts(page_url, event_type, description,
                                     previous_title, previous_description)
        return self._call(screenshot_path, prompt_text)

    def analyze_interaction(self, screenshot_path, page_url,
                            element_description, interaction_type, detail):
        prompt = INTERACTION_PROMPT.format(
            url=page_url, action=element_description,
            interaction_type=interaction_type, detail=detail,
        )
        return self._call(screenshot_path, prompt)


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

PROVIDERS = {
    "anthropic": AnthropicProvider,
    "openai": OpenAIProvider,
    "google": GoogleProvider,
}


def create_ai_service() -> BaseAIProvider:
    provider = settings.ai_provider.lower()
    if provider not in PROVIDERS:
        raise ValueError(
            f"Proveedor de IA no soportado: '{provider}'. "
            f"Opciones válidas: {', '.join(PROVIDERS.keys())}"
        )
    return PROVIDERS[provider]()


# Default singleton — same interface as before
ai_service = create_ai_service()
