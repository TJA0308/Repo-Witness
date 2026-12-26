"""Small reproductions of failures observed in three pinned public repositories."""
import pytest

from repo_witness.analyzer import analyze_demo
from repo_witness.models import EvidenceSnippet, Verdict
from repo_witness.readme_claims import extract_candidate_claims
from repo_witness.verdicts import classify_claim


def _snippet(path: str, line: str) -> EvidenceSnippet:
    return EvidenceSnippet(path=path, start_line=1, end_line=1, excerpt=f"1: {line}")


def test_wrapped_readme_and_feature_bullets_are_complete_suggestions():
    readme = """# Example

The project aims to make it easy to
implement an intended API.

## Features

- Automatic help page generation
- HTTP/1.1 and HTTP/2 support

## Donate

Our group develops and supports tools.
"""
    assert extract_candidate_claims(readme) == [
        "Provides automatic help page generation.",
        "Supports HTTP/1.1 and HTTP/2.",
    ]


def test_version_claim_uses_manifest_and_keeps_broad_scope_partial(tmp_path):
    (tmp_path / "README.md").write_text("HTTPX requires Python 3.9+.\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "httpx"\nrequires-python = ">=3.9"\n', encoding="utf-8"
    )
    supported = analyze_demo(tmp_path, ["HTTPX requires Python 3.9+."],
                             {"HTTPX requires Python 3.9+.": "README.md"}).audits[0]
    assert supported.verdict == Verdict.VERIFIED
    assert supported.evidence[0].path == "pyproject.toml"
    broader = analyze_demo(tmp_path, ["HTTPX officially supports Python 3.9+."],
                           {"HTTPX officially supports Python 3.9+.": "README.md"}).audits[0]
    assert broader.verdict == Verdict.PARTIALLY_VERIFIED


def test_other_project_version_does_not_verify(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.10"\n', encoding="utf-8"
    )
    audit = analyze_demo(tmp_path, ["Requires Python 3.9+."]).audits[0]
    assert audit.verdict == Verdict.INSUFFICIENT_EVIDENCE


@pytest.mark.parametrize("source", [
    '[tool.example]\nrequires-python = ">=3.9"',
    '[project]\ndescription = \'\'\'\nrequires-python = ">=3.9"\n\'\'\'\nrequires-python = ">=3.12"',
    '[project]\nrequires-python = ">=3.9"\ninvalid = [',
    '[project]\nrequires-python = ">=3.9"\ndynamic = ["requires-python"]',
    '[project]\nrequires-python = ">=3.9,>=3.12"',
    '[project]\nrequires-python = ">=3.9,<3.8"',
    '[project]\nrequires-python = ">=3.9,!=3.9"',
    '[project]\nrequires-python = ">=3.9,broken"',
])
def test_misleading_or_invalid_python_metadata_never_verifies(tmp_path, source):
    (tmp_path / "pyproject.toml").write_text(source, encoding="utf-8")
    audit = analyze_demo(tmp_path, ["Requires Python 3.9+."]).audits[0]
    assert audit.verdict not in {Verdict.VERIFIED, Verdict.PARTIALLY_VERIFIED}


@pytest.mark.parametrize("source", [
    '[project]\nrequires-python = ">=3.9"',
    '[project]\nrequires-python = ">=3.9,<4"',
    'project.requires-python = ">=3.9"',
])
def test_python_minimum_requires_full_metadata_and_real_citation(tmp_path, source):
    (tmp_path / "pyproject.toml").write_text(source, encoding="utf-8")
    audit = analyze_demo(tmp_path, ["Requires Python 3.9+."]).audits[0]
    assert audit.verdict == Verdict.VERIFIED
    # A window alone cannot establish its TOML table or full document validity.
    assert classify_claim(audit.claim, audit.evidence).verdict != Verdict.VERIFIED


def test_unrelated_negation_in_real_documentation_is_not_a_contradiction():
    cases = [
        ("Supports HTTP/1.1 and HTTP/2.", "docs/advanced/extensions.md",
         "When using HTTP/2 there is no further response versioning included in the protocol."),
        ("Supports strict timeouts everywhere.", "docs/compatibility.md",
         "HTTPX defaults to including timeouts, while Requests has no timeouts by default."),
        ("Supports international domains and URLs.", "src/requests/models.py",
         "# Bare domains aren't valid URLs."),
        ("Supports automatic help page generation.", "docs/documentation.md",
         "A parameter merely named help does not disable the default help parameter."),
    ]
    for claim, path, line in cases:
        assert classify_claim(claim, [_snippet(path, line)]).verdict != Verdict.CONTRADICTED


def test_direct_conflicts_still_surface():
    assert classify_claim("Uses PostgreSQL for storage.", [
        _snippet("src/storage.py", "# This service does not use PostgreSQL."),
    ]).verdict == Verdict.CONTRADICTED
    assert classify_claim("Sends telemetry to an external collector.", [
        _snippet("src/app.py", "# This build does not send telemetry anywhere."),
    ]).verdict == Verdict.CONTRADICTED
    assert classify_claim("Uses SQLite for local storage.", [
        _snippet("src/config.py", '# sqlite was dropped in v2'),
    ]).verdict == Verdict.CONTRADICTED


def test_negation_bound_to_a_different_subject_is_not_a_contradiction():
    # The negated predicate must attach to the claim's own term. A second
    # subject later in the sentence denies itself, not the claim.
    cases = [
        ("Uses Redis for caching.", "docs/cache.md",
         "Redis is used for caching, but memcached is not supported."),
        ("Uses Postgres for storage.", "docs/adr.md",
         "Postgres is the primary store; MySQL is not supported."),
    ]
    for claim, path, line in cases:
        assert classify_claim(claim, [_snippet(path, line)]).verdict != Verdict.CONTRADICTED


def test_weighing_options_only_conflicts_when_something_else_was_picked():
    chosen = _snippet("docs/adr.md", "We evaluated Kafka and RabbitMQ and chose Kafka.")
    assert classify_claim("Uses Kafka for the event bus.", [chosen]).verdict != Verdict.CONTRADICTED

    passed_over = _snippet("src/cache.py", "# We evaluated Redis and selected Memcached instead.")
    assert classify_claim("Uses Redis as the cache backend.", [passed_over]).verdict == Verdict.CONTRADICTED


def test_a_parsed_declaration_outranks_a_dismissive_comment(tmp_path):
    # The dependency is declared. A trailing "not used yet" comment is an
    # opinion about usage, not a denial of the declaration.
    claim = "Declares requests as a Python dependency."
    snippet = _snippet("requirements.txt", "requests>=2  # not used in the CLI yet")
    assert classify_claim(claim, [snippet]).verdict == Verdict.VERIFIED


def test_an_unparseable_python_file_does_not_end_the_audit(tmp_path):
    # Deeply nested expressions exhaust the parser rather than raising
    # SyntaxError. One such file must not lose every claim in the run.
    (tmp_path / "README.md").write_text("- Imports pytest in Python tests.\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_aaa_big.py").write_text("x = " + "+".join(["1"] * 50000) + "\n", encoding="utf-8")
    (tests_dir / "test_zzz.py").write_text("import pytest\n\ndef test_ok():\n    assert True\n", encoding="utf-8")

    claims = ["Imports pytest in Python tests.", "Declares requests as a Python dependency."]
    report = analyze_demo(tmp_path, claims, {claim: "README.md" for claim in claims})

    assert [audit.claim for audit in report.audits] == claims
    # The valid sibling file is still reached, so the bad file was skipped.
    assert report.audits[0].verdict == Verdict.VERIFIED
