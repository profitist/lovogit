import asyncio
import hashlib
import json
import shutil
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx

from lovogit.agent.comparer.context import collect_context
from lovogit.agent.update_sources.extractor import (
    SourceAnalysisError,
    UpdateChangeExtractor,
)
from lovogit.app.dependencies.inventory import read_dependency_inventory
from lovogit.app.project_update.artifacts import create_run_directory, write_json
from lovogit.app.project_update.code_evidence import verify_location
from lovogit.app.project_update.dto import (
    ChangeSearchDTO,
    ProjectUpdateRequest,
    ProjectUpdateResultDTO,
    StageResultDTO,
)
from lovogit.app.project_update.report import save_report
from lovogit.app.project_update.tracing import RunTrace, TraceCallbacks
from lovogit.app.providers.github.dto import ResolvedRepoDTO, SourceSnapshotDTO
from lovogit.app.providers.llm.client import create_update_model
from lovogit.app.providers.pypi.dto import PackageInfoDTO
from lovogit.app.update_sources.analysis import analyze_sources
from lovogit.app.update_sources.dto import (
    FetchedSourceDTO,
    ReleaseSourcesDTO,
    RequirementDifferenceDTO,
    SourceLinkDTO,
    SourceOriginDTO,
    UpdateSourceFetchResultDTO,
    UpdateSourceRequest,
    UpdateSourcesDTO,
)
from lovogit.cfg.project_update import ProjectUpdateSettings, UpdateModelSettings
from lovogit.cfg.source_analysis import SourceAnalysisSettings
from lovogit.index.worker import open_index, run_index_operation


class DemoRunner:
    def __init__(self, checkout: Path):
        self._checkout = checkout.resolve()
        self._demo = self._checkout / "demo"

    def settings(self):
        overrides = json.loads((self._demo / "model.json").read_text())
        return UpdateModelSettings(_env_file=self._checkout / ".env", **overrides)

    async def run(self, case: str = "parcelwatch") -> Path:
        if case != "parcelwatch":
            raise ValueError(f"Unknown local demo case: {case}")
        folder = create_run_directory(self._checkout, f"demo-{case}")
        result = ProjectUpdateResultDTO(
            folder.name, ProjectUpdateRequest(f"local:{case}", "httpx", "requirements")
        )
        limits = ProjectUpdateSettings(
            UPDATE_DEADLINE=240,
            UPDATE_COMPARE_TIMEOUT=180,
            UPDATE_MODEL_CALLS=20,
            UPDATE_TOOL_CALLS=48,
        )
        trace = RunTrace(folder, limits)
        started = asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(limits.UPDATE_DEADLINE):
                with _stage(result, folder, trace, "snapshot") as observation:
                    snapshot, manifest = self._snapshot(case, folder)
                    manifest["connect_retries"] = 1
                    result.repo = snapshot.repo
                    write_json(folder / "inputs.json", manifest)
                    observation["input_manifest"] = manifest
                with _stage(result, folder, trace, "inventory"):
                    result.inventory = await run_index_operation(
                        None, read_dependency_inventory, snapshot, source="requirements"
                    )
                    dependencies = result.inventory.dependencies
                    if (
                        len(dependencies) != 1
                        or dependencies[0].current_version != "0.27.2"
                    ):
                        raise ValueError(f"Unexpected dependency inventory for {case}")
                with _stage(result, folder, trace, "saved_source") as observation:
                    result.fetching = self._read_source(folder)
                    observation["source"] = json.loads(
                        (folder / "source-manifest.json").read_text()
                    )
                    observation["text"] = result.fetching.results[0].text
                settings = self.settings()
                trace.protect(settings.LLM_API_KEY.get_secret_value())
                callbacks = [TraceCallbacks(trace)]
                transport = httpx.AsyncHTTPTransport(retries=1, trust_env=False)
                async with httpx.AsyncClient(
                    trust_env=False, transport=transport
                ) as client:
                    with _stage(result, folder, trace, "extraction") as observation:
                        observation["connect_retries"] = 1
                        model = create_update_model(
                            settings,
                            limits,
                            role="extraction",
                            client=client,
                            callbacks=callbacks,
                        )
                        result.extraction = await analyze_sources(
                            result.fetching,
                            UpdateChangeExtractor(
                                model,
                                SourceAnalysisSettings(
                                    SOURCE_ANALYSIS_CALL_TIMEOUT=120
                                ),
                            ),
                        )
                        changes = [
                            change
                            for change in result.extraction.changes
                            if any(
                                "proxies" in entry.quote for entry in change.evidence
                            )
                        ]
                        if result.extraction.status != "completed":
                            failed = next(
                                (
                                    item
                                    for item in result.extraction.documents
                                    if item.status != "processed"
                                ),
                                None,
                            )
                            reason = result.extraction.status
                            if failed is not None:
                                reason = failed.reason or failed.status
                            raise SourceAnalysisError(
                                failed.source_id if failed else "source-0",
                                reason,
                            )
                        if not changes:
                            raise ValueError(
                                "No fully validated proxies change extracted from saved source"
                            )
                    with _stage(result, folder, trace, "index"):
                        async with open_index(
                            snapshot.root, folder / "code-index.sqlite"
                        ) as (toolkit, executor):
                            with _stage(
                                result, folder, trace, "compare"
                            ) as observation:
                                observation["connect_retries"] = 1
                                model = create_update_model(
                                    settings,
                                    limits,
                                    role="compare",
                                    client=client,
                                    callbacks=callbacks,
                                )
                                for number, change in enumerate(changes):
                                    search = ChangeSearchDTO(
                                        f"change-{result.extraction.changes.index(change)}",
                                        outcome="running",
                                        reason=None,
                                    )
                                    result.searches.append(search)
                                    with trace.observe(f"investigate-proxies-{number}"):
                                        response = await collect_context(
                                            {
                                                "repository_id": f"local:{case}",
                                                "repository_sha": snapshot.repo.commit_sha,
                                                "change": {
                                                    "package": "httpx",
                                                    "current_version": "0.27.2",
                                                    "target_version": "0.28.0",
                                                    "changed_api": change.symbol or "",
                                                    "change_description": change.description,
                                                },
                                            },
                                            model=model,
                                            toolkit=toolkit,
                                            executor=executor,
                                            config={
                                                "callbacks": callbacks,
                                                "recursion_limit": limits.UPDATE_MODEL_CALLS
                                                * 4
                                                + 8,
                                            },
                                            timeout=limits.UPDATE_COMPARE_TIMEOUT,
                                            model_call_limit=limits.UPDATE_MODEL_CALLS,
                                            tool_call_limit=limits.UPDATE_TOOL_CALLS,
                                        )
                                    search.context = response["context"]
                                    search.locations = [
                                        verify_location(item, snapshot, limits)
                                        for item in search.context["usages"]
                                    ]
                                    search.related_tests = [
                                        verify_location(
                                            {"file": path, "line": 1}, snapshot, limits
                                        )
                                        for path in search.context["related_tests"]
                                    ]
                                    for location in (
                                        search.locations + search.related_tests
                                    ):
                                        location["permalink"] = None
                                    complete = search.context[
                                        "analysis_complete"
                                    ] and all(
                                        item["verified"]
                                        for item in search.locations
                                        + search.related_tests
                                    )
                                    search.outcome = (
                                        "completed" if complete else "partial"
                                    )
                                    search.reason = (
                                        None
                                        if complete
                                        else "incomplete_or_unverified_search"
                                    )
                result.status = (
                    "completed"
                    if all(search.outcome == "completed" for search in result.searches)
                    else "partial"
                )
        except asyncio.CancelledError, KeyboardInterrupt:
            result.reason = "cancelled"
            raise
        except Exception as error:  # noqa: BLE001
            result.reason = (
                error.reason
                if isinstance(error, SourceAnalysisError)
                else type(error).__name__
            )
            result.diagnostics.append(f"Local case {case}: {type(error).__name__}")
            for search in result.searches:
                if search.outcome == "running":
                    search.outcome = "failed"
                    search.reason = type(error).__name__
        finally:
            result.ended_at = datetime.now(UTC).isoformat()
            result.limitations.extend(
                [
                    "local_educational_project",
                    "fixed_target_0.28.0_not_latest_selection",
                    "saved_official_release_notes",
                    "search_scoped_to_proxies_removal",
                    "tests_not_executed_compatibility_not_proven",
                ]
            )
            trace.save()
            save_report(result, folder)
            write_json(
                folder / "timing.json",
                {
                    "seconds": asyncio.get_running_loop().time() - started,
                    "run_id": folder.name,
                },
            )
        return folder

    def _snapshot(self, case, folder):
        source = self._demo / "projects" / case
        root = folder / "snapshot"
        shutil.copytree(source, root)
        files = {
            path.relative_to(root).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }
        digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        manifest = {
            "run_id": folder.name,
            "case": case,
            "snapshot_kind": "local-content-sha256",
            "snapshot_sha256": digest,
            "files": files,
            "request": "Check proxies removal in httpx 0.27.2 to 0.28.0",
            "current_version": "0.27.2",
            "target_version": "0.28.0",
        }
        repo = ResolvedRepoDTO(
            0, f"local/{case}", f"local:{case}", "local-content", digest
        )
        return SourceSnapshotDTO(repo, root), manifest

    def _read_source(self, folder):
        source = self._demo / "sources"
        manifest = json.loads((source / "manifest.json").read_text())
        text_bytes = (source / "httpx-0.28.0.md").read_bytes()
        if hashlib.sha256(text_bytes).hexdigest() != manifest["sha256"]:
            raise ValueError("Saved httpx release notes hash mismatch")
        text = text_bytes.decode("utf-8")
        shutil.copyfile(source / "httpx-0.28.0.md", folder / "source.md")
        write_json(folder / "source-manifest.json", manifest)
        metadata = json.loads((source / "metadata.json").read_text())
        releases = []
        for role, version in (("current", "0.27.2"), ("target", "0.28.0")):
            origin = SourceOriginDTO(role, "httpx", version, version)
            info = PackageInfoDTO(**metadata[role])
            releases.append(ReleaseSourcesDTO(origin, info, bool(info.description), ()))
        origin = releases[1].origin
        link = SourceLinkDTO(
            origin, "project_urls", "Release notes", manifest["url"], "release_notes"
        )
        sources = UpdateSourcesDTO(
            UpdateSourceRequest("httpx", "0.27.2", "0.28.0"),
            *releases,
            RequirementDifferenceDTO(
                releases[0].metadata.requires_python,
                releases[1].metadata.requires_python,
                tuple(
                    sorted(
                        set(releases[1].metadata.requires_dist)
                        - set(releases[0].metadata.requires_dist)
                    )
                ),
                tuple(
                    sorted(
                        set(releases[0].metadata.requires_dist)
                        - set(releases[1].metadata.requires_dist)
                    )
                ),
            ),
        )
        return UpdateSourceFetchResultDTO(
            sources,
            True,
            (
                FetchedSourceDTO(
                    (link,),
                    "fetched",
                    requested_url=manifest["url"],
                    final_url=manifest["url"],
                    content_type="text/markdown",
                    encoding="utf-8",
                    text=text,
                ),
            ),
        )


@contextmanager
def _stage(result, folder, trace, name):
    result.stages[name] = StageResultDTO("running", "")
    print(f"{name}…", flush=True)
    try:
        with trace.observe(name) as observation:
            yield observation
        result.stages[name] = StageResultDTO("completed", "")
    except BaseException as error:
        result.stages[name] = StageResultDTO("failed", type(error).__name__)
        raise
    finally:
        trace.save()
        save_report(result, folder)
