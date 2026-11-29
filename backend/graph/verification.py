"""Host-only evidence gate. Never registered as a model tool or prompt source."""

import hashlib
import json
from dataclasses import asdict, dataclass

if __package__ == "graph":
    from agents.contracts import Location
    from evidence.store import load_corpus
    from oracle.shipping_contract import compare_quote
    from storage.safety import content_hash
    from tools._config import github_settings, sandbox_origin
    from tools.investigation_models import CheckoutObservation, GithubSource
else:
    from ..agents.contracts import Location
    from ..evidence.store import load_corpus
    from ..oracle.shipping_contract import compare_quote
    from ..storage.safety import content_hash
    from ..tools._config import github_settings, sandbox_origin
    from ..tools.investigation_models import CheckoutObservation, GithubSource


@dataclass(frozen=True)
class GateResult:
    behavior: str
    explanation: str
    evidence_ids: tuple
    checks: tuple[dict, ...]
    location: Location | None


def check_location(location, evidence):
    if location is None:
        return None
    item = next((e for e in evidence if e.id == location.evidence_id), None)
    if item is None or item.category != "github_source":
        return None
    try:
        source = GithubSource.model_validate_json(json.dumps(item.payload))
        settings = github_settings()
        identity = settings.identity(source.release)
        expected_link = source.permalink + f"#L{location.start_line}"
        if location.end_line != location.start_line:
            expected_link += f"-L{location.end_line}"
        if (
            content_hash(item.payload) != item.content_hash
            or source.commit_sha != identity.commit_sha
            or source.repository != identity.repository
            or source.path not in settings.allowed_paths(source.release)
            or source.permalink
            != (
                f"https://github.com/{source.repository}/blob/"
                f"{source.commit_sha}/{source.path}"
            )
            or hashlib.sha256(source.content.encode()).hexdigest()
            != source.source_sha256
            or (
                source.path == identity.source_path
                and source.source_sha256 != identity.source_sha256
            )
            or location.path != source.path
            or location.commit_sha != source.commit_sha
            or not 1 <= location.start_line <= location.end_line <= len(source.lines)
            or location.permalink != expected_link
        ):
            return None
        return location
    except (ValueError, KeyError):
        return None


def applicable_policy(item, at):
    if (
        item.category != "policy_section"
        or content_hash(item.payload) != item.content_hash
    ):
        return False
    for document in load_corpus().policies:
        # Only the approved USD checkout contract can authorize this oracle.
        if document.document_id not in ("POL-100", "POL-110"):
            continue
        metadata = document.model_dump(mode="json", exclude={"sections"})
        if (
            item.payload.get("document") != metadata
            or document.approval_status != "approved"
            or document.approved_at is None
            or document.approved_at > at
            or document.effective_from > at.date()
            or (document.effective_until and at.date() > document.effective_until)
        ):
            continue
        for section in document.sections:
            if item.source_id == section.section_id and item.payload.get(
                "section"
            ) == section.model_dump(mode="json"):
                return True
    return False


def evaluate(evidence, executions, lease, assessment):
    """Derive behavior from original and fresh replay, never the proposed verdict."""
    identities = github_settings()
    tools = {t.id: t for t in executions}
    observations = []
    failures = False
    for item in evidence:
        if item.category != "checkout_observation":
            continue
        tool = tools.get(item.execution_id)
        if not tool or tool.tool_name != "run_checkout_quote":
            continue
        if tool.status != "succeeded":
            failures = True
            continue
        try:
            observation = CheckoutObservation.model_validate_json(
                json.dumps(item.payload)
            )
            if (
                content_hash(item.payload) != item.content_hash
                or tool.result != item.payload
                or tool.arguments != observation.request.model_dump(mode="json")
                or observation.url != sandbox_origin() + observation.path
                or observation.status != "success"
                or observation.http_status != 200
                or observation.response is None
                or any(
                    getattr(observation.response, k) != v
                    for k, v in observation.request.model_dump().items()
                )
            ):
                continue
            comparison = compare_quote(
                observation.request.subtotal_cents,
                observation.request.discount_percent,
                observation.response.model_dump(),
            )
            observations.append((item, tool, observation, comparison))
        except (ValueError, KeyError):
            continue
    location = check_location(assessment.suspected_location, evidence)
    checks = tuple(
        {
            "evidence_id": str(item.id),
            "stage": tool.stage,
            "release_commit_sha": identities.identity(obs.request.release).commit_sha,
            "release_source_url": identities.identity(obs.request.release).source_url,
            "release_identity_basis": "packaged_manifest_not_deployment_attestation",
            "request": obs.request.model_dump(mode="json"),
            "actual": obs.response.model_dump(mode="json"),
            "expected": asdict(comparison.expected),
            "mismatched_fields": list(comparison.mismatched_fields),
        }
        for item, tool, obs, comparison in observations
    )
    fresh = [
        x
        for x in observations
        if x[1].stage == lease.stage and x[1].fence == lease.fence
    ]
    cited = set(assessment.evidence_ids)
    for replay in fresh:
        item, tool, obs, comparison = replay
        policies = [
            e
            for e in evidence
            if e.id in cited and applicable_policy(e, obs.executed_at)
        ]
        required_sections = {"POL-100-S1", "POL-100-S2", "POL-110-S1", "POL-110-S2"}
        if not required_sections.issubset(e.source_id for e in policies):
            continue

        def same_input(x):
            return (
                x[2].request.subtotal_cents == obs.request.subtotal_cents
                and x[2].request.discount_percent == obs.request.discount_percent
            )

        originals = [
            x
            for x in observations
            if x[1].stage in ("reproduction", "follow_up")
            and same_input(x)
            and x[2].request.release == obs.request.release
        ]
        baseline = [
            x
            for x in observations
            if same_input(x)
            and tuple(map(int, x[2].request.release[1:].split(".")))
            < tuple(map(int, obs.request.release[1:].split(".")))
            and x[3].matches
        ]
        ids = tuple(
            dict.fromkeys(
                [
                    *(e.id for e in policies),
                    item.id,
                    *(x[0].id for x in originals),
                    *(x[0].id for x in baseline),
                    *([location.evidence_id] if location else []),
                ]
            )
        )
        if (
            not comparison.matches
            and originals
            and baseline
            and assessment.proposed_behavior == "verified_regression"
            and not assessment.challenge
            and any(
                not x[3].matches and x[2].response == obs.response for x in originals
            )
        ):
            return GateResult(
                "verified_regression",
                "Independent policy comparison failed on original and fresh replay; "
                "the same input conformed on the other pinned release. Code cause "
                "remains suspected or unknown; deployment identity is not attested.",
                ids,
                checks,
                location,
            )
        if comparison.matches and originals and all(x[3].matches for x in observations):
            return GateResult(
                "not_reproduced_in_tested_scope",
                "Recorded tested inputs and fresh replay conformed to applicable "
                "policy. Untested behavior remains unknown.",
                ids,
                checks,
                location,
            )
    return GateResult(
        "environment_blocked"
        if failures and not observations
        else "insufficient_evidence",
        "Evidence did not establish applicable policy, equivalent release comparison "
        "and independent replay for a supported conclusion.",
        (),
        checks,
        location,
    )
