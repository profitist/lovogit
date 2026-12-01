import html
import json
from pathlib import Path

from IPython.display import HTML


class RunView:
    def __init__(self, folder: Path):
        self._folder = Path(folder)
        self._report = json.loads((self._folder / "report.json").read_text())
        self._trace = json.loads((self._folder / "trace.json").read_text())
        if (
            self._report["run_id"] != self._trace["run_id"]
            or self._trace["run_id"] != self._folder.name
        ):
            raise ValueError(f"Report and trace run IDs differ in {self._folder.name}")

    def result(self):
        report = self._report
        timing = json.loads((self._folder / "timing.json").read_text())
        body = f"<h2>httpx 0.27.2 → 0.28.0</h2><p>Запуск: <code>{_escape(report['run_id'])}</code></p>"
        body += f"<p>Статус: <b>{_escape(report['status'])}</b>. Время: {timing['seconds']:.1f} с.</p>"
        if report["reason"]:
            body += f"<p>Причина: {_escape(report['reason'])}. Этап ошибки виден в трейсе.</p>"
            if report["reason"] == "model_error":
                body += "<p>Не удалось получить ответ модели при чтении release notes. Поиск по проекту не начинался. Проверьте вложенную ошибку model в трейсе.</p>"
        changes = {
            f"change-{i}": change
            for i, change in enumerate(
                (report.get("extraction") or {}).get("changes", [])
            )
        }
        for search in report["searches"]:
            change = changes[search["change_id"]]
            body += f"<h3>{_escape(change['description'])}</h3>"
            for evidence in change["evidence"]:
                body += f"<blockquote>{_escape(evidence['quote'])}</blockquote>"
            body += f"<p>Поиск: {_escape(search['outcome'])}</p>"
            for location in search["locations"]:
                body += f"<h4>{_escape(location['file'])}:{location['line']} · координаты проверены: {location['verified']}</h4>"
                lines = []
                for number, line in enumerate(
                    location["snippet"].splitlines(),
                    location.get("snippet_start_line", 1),
                ):
                    text = _escape(f"{number:>3} {line}")
                    lines.append(
                        f"<mark>{text}</mark>" if number == location["line"] else text
                    )
                body += f"<p>{_escape(location.get('reason', ''))}</p><pre>{chr(10).join(lines)}</pre>"
            if not search["locations"]:
                if search["outcome"] == "completed":
                    body += "<p>Использований удалённого аргумента не найдено в пределах выполненного поиска.</p>"
                else:
                    body += "<p>Поиск не завершён. Наличие использований удалённого аргумента не установлено.</p>"
        if any(search["locations"] for search in report["searches"]):
            body += "<p>Найденный вызов требует проверки перед обновлением.</p>"
        body += "<p>Тесты приложения не выполнялись, совместимость не доказана.</p>"
        return HTML(body)

    def trace(self):
        spans = self._trace["spans"]
        by_id = {span["id"]: span for span in spans}
        body = f"<h2>Трейс запуска <code>{_escape(self._trace['run_id'])}</code></h2>"
        body += f"<p>Trace ID: <code>{_escape(self._trace['trace_id'])}</code>. Усечение: {self._trace['truncated']}.</p>"
        body += "<table><tr><th>Шаг</th><th>Тип</th><th>Секунды</th><th>Ошибка</th><th>Токены</th></tr>"
        for span in spans:
            depth, parent = 0, span.get("parent_id")
            visited = set()
            while parent in by_id and parent not in visited:
                visited.add(parent)
                depth += 1
                parent = by_id[parent].get("parent_id")
            seconds = (span.get("end_ns", span["start_ns"]) - span["start_ns"]) / 1e9
            body += f"<tr><td>{'↳ ' * depth}{_escape(span['name'])}</td><td>{_escape(span['kind'])}</td><td>{seconds:.2f}</td><td>{_escape(span.get('error_type', ''))}</td><td>{_escape(span.get('usage', {}).get('total', ''))}</td></tr>"
        body += "</table><h3>Настоящие входы и ответы</h3>"
        for span in spans:
            if span["kind"] in {"generation", "tool"}:
                body += f"<details><summary>{_escape(span['kind'])}: {_escape(span['name'])}</summary><pre>{_escape(json.dumps(span, ensure_ascii=False, indent=2))}</pre></details>"
        return HTML(body)

    def evidence(self):
        manifest = json.loads((self._folder / "source-manifest.json").read_text())
        source = (self._folder / "source.md").read_text()
        body = f"<h2>Документ и шаг поиска</h2><p>Запуск: <code>{_escape(self._report['run_id'])}</code></p>"
        body += f"<p><a href='{_escape(manifest['url'])}'>Официальные release notes httpx 0.28.0</a>. Сохранённая копия полного текста релиза.</p>"
        body += f"<p>SHA-256: <code>{_escape(manifest['sha256'])}</code></p>"
        highlighted = _escape(source)
        for change in (self._report.get("extraction") or {}).get("changes", []):
            for item in change["evidence"]:
                if "proxies" in item["quote"]:
                    quote = _escape(item["quote"])
                    highlighted = highlighted.replace(quote, f"<mark>{quote}</mark>")
        body += f"<details open><summary>Источник с использованной цитатой</summary><pre>{highlighted}</pre></details>"
        tools = [span for span in self._trace["spans"] if span["kind"] == "tool"]
        for span in tools:
            body += f"<details><summary>{_escape(span['name'])}: {_escape(str(span.get('input', ''))[:160])}</summary><pre>{_escape(json.dumps({'input': span.get('input'), 'output': span.get('output')}, ensure_ascii=False, indent=2))}</pre></details>"
        return HTML(body)


def metrics_table(summary):
    rows = "".join(
        f"<tr><td>{_escape(item['case'])}</td><td>{item['success']}</td><td>{_escape(item['reason'])}</td><td>{item['seconds']:.1f}</td></tr>"
        for item in summary["results"]
    )
    return HTML(
        f"<h2>{summary['successes']} из {len(summary['results'])} сценариев</h2>"
        "<p>Метрика: правильно разобранные случаи удаления proxies, включая отсутствие использования.</p>"
        "<table><tr><th>Пример</th><th>Успех</th><th>Причина</th><th>Секунды</th></tr>"
        f"{rows}</table>"
    )


def _escape(value):
    return html.escape(str(value), quote=True)
