from weasyprint import HTML


class ExporterService:
    def export_pdf(self, html_content: str, output_path: str):
        HTML(string=html_content).write_pdf(output_path)

    def export_html(self, html_content: str, output_path: str):
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_content)


exporter_service = ExporterService()
