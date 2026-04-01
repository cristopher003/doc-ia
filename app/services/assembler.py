import base64
import os

from jinja2 import Environment, FileSystemLoader

from app.models import PageResult

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AssemblerService:
    def __init__(self):
        self.env = Environment(
            loader=FileSystemLoader(os.path.join(BASE_DIR, "templates")),
            autoescape=True,
        )

    def assemble_html(self, title: str, pages: list[PageResult]) -> str:
        """Render page results into a complete HTML manual."""
        template = self.env.get_template("manual_template.html")

        pages_data = []
        for page in pages:
            pages_data.append(
                {
                    "url": page.url,
                    "page_title": page.page_title,
                    "description": page.description,
                    "image_b64": self._encode_file(page.screenshot_path),
                    "instructions": page.instructions,
                    "tips": page.tips,
                }
            )

        return template.render(title=title, pages=pages_data)

    def _encode_file(self, path: str) -> str:
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode()
        return ""


assembler_service = AssemblerService()
