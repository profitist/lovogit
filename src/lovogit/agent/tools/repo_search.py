from functools import partial

from langchain.tools import tool
from langchain_core.tools import BaseTool, ToolException

from lovogit.index.api import Toolkit
from lovogit.index.worker import run_index_operation


def create_repo_search_tools(toolkit: Toolkit, *, executor=None) -> list[BaseTool]:
    """Обернуть операции Toolkit в инструменты LangChain для поиска по репозиторию.

    Args:
        toolkit: Инструментарий, созданный с RepoIndex нужного репозитория.

    Returns:
        Инструменты с именами, описаниями и схемами аргументов методов Toolkit.
        Каждый инструмент сохраняет привязку к переданному экземпляру.
    """
    return [
        _search_tool(method, executor)
        for method in (
            toolkit.search_symbols,
            toolkit.search,
            toolkit.search_page,
            toolkit.best_symbol,
            toolkit.symbol_context,
            toolkit.references,
            toolkit.implementations,
            toolkit.callers,
            toolkit.callees,
            toolkit.inspect_symbol,
            toolkit.inspect_text,
            toolkit.search_text,
            toolkit.outline,
            toolkit.outline_text,
            toolkit.read_file,
            toolkit.get_tree,
        )
    ]


def _search_tool(method, executor):
    result = tool(method)
    result.func = partial(_invoke_search, method)
    result.handle_tool_error = True
    if executor is not None:

        async def invoke(*args, **kwargs):
            return await run_index_operation(
                executor, _invoke_search, method, *args, **kwargs
            )

        result.coroutine = invoke
    return result


def _invoke_search(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except FileNotFoundError as error:
        if method.__name__ != "read_file":
            raise
        path = kwargs.get("path", args[0] if args else "")
        raise ToolException(
            f"Cannot read {path!r}: file not found. Use get_tree to check available "
            "files. Paths are relative to the repository root: pass app.py, not "
            "snapshot/app.py when snapshot is the tree heading. Correct the path "
            "and retry; a missing path does not mean the API is unused."
        ) from error
