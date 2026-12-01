"""
WHO ICD-11 MMS — reading WHO's release file and importing it (ICD11.md beside this file).

The release file is WHO's simple tabulation zip, vendored unchanged under
`who/icd11-mms-<release>/` with its SHA-256 pinned in RELEASES. Nothing here
writes a code or a title that is not in that file.

`import_release` takes the model classes as arguments so the same code runs
from the `import_icd11` command and from the data migration (historical models).
"""

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from django.db import transaction
from django.utils import timezone

WHO_DIR = Path(__file__).resolve().parent / "who"

# FHIR Coding.system for ICD-11 MMS (HL7 THO NamingSystem "ICD11MMS"; the URI
# Kenya Core's own Condition example uses). VERIFY: Coding.version for ICD-11
# is not confirmed for Kenya Core / the SHR, so no version is emitted.
FHIR_SYSTEM = "http://id.who.int/icd/release/11/mms"

SOURCE_WHO = "WHO"
SOURCE_LOCAL_STUB = "LOCAL_STUB"


@dataclass(frozen=True)
class ReleaseFile:
    release: str
    path: Path
    sha256: str
    url: str
    member: str = "SimpleTabulation-ICD-11-MMS-en.txt"


# Releases whose file is vendored in this repository, each pinned to its hash.
RELEASES = {
    "2026-01": ReleaseFile(
        release="2026-01",
        path=WHO_DIR / "icd11-mms-2026-01" / "SimpleTabulation-ICD-11-MMS-en.zip",
        sha256="f1356588f40953a83e3af2b662deab47c5e269f944d1ea4ed0cfeb2007c7cd39",
        url=(
            "https://icdcdn.who.int/static/releasefiles/2026-01/"
            "SimpleTabulation-ICD-11-MMS-en.zip"
        ),
    ),
}

# The simple tabulation's header, in order. The file has one more header cell,
# "Version:<label>", with no data under it.
COLUMNS = (
    "Foundation URI",
    "Linearization URI",
    "Code",
    "BlockId",
    "Title",
    "ClassKind",
    "DepthInKind",
    "IsResidual",
    "ChapterNo",
    "BrowserLink",
    "isLeaf",
    "Primary tabulation",
    "Grouping1",
    "Grouping2",
    "Grouping3",
    "Grouping4",
    "Grouping5",
    "CodingNote",
    "Parent",
)
VERSION_PREFIX = "Version:"
# Chapters whose categories may be chosen as a diagnosis. Chapter X (extension
# codes) only qualifies a stem code, and chapter V (functioning) is an
# assessment, not a diagnosis — both are stored but never pickable.
PICKABLE_CHAPTERS = frozenset(f"{n:02d}" for n in range(1, 27))
_DEPTH_DASHES = re.compile(r"^(?:- )+")
BATCH_SIZE = 2000


class Icd11ImportError(Exception):
    pass


@dataclass
class Icd11Row:
    code: str
    title: str
    title_raw: str
    class_kind: str
    depth_in_kind: int | None
    is_residual: bool | None
    chapter_no: str
    is_leaf: bool | None
    primary_tabulation: bool | None
    foundation_uri: str
    linearization_uri: str
    parent_uri: str
    coding_note: str
    # Ours, derived from WHO's Parent column: the nearest block above the
    # category, and the parent's code when the parent is itself a category.
    block_id: str = ""
    parent_code: str = ""

    @property
    def pickable(self):
        return self.class_kind == "category" and self.chapter_no in PICKABLE_CHAPTERS


@dataclass
class ParsedRelease:
    version_label: str
    entity_count: int
    categories: list = field(default_factory=list)

    @property
    def pickable_count(self):
        return sum(1 for row in self.categories if row.pickable)


@dataclass
class ImportResult:
    release: str
    sha256: str
    entity_count: int
    category_count: int
    pickable_count: int
    created: int = 0
    refreshed: int = 0
    stubs_replaced: int = 0
    stub_conflicts: list = field(default_factory=list)

    def summary(self):
        parts = [
            f"ICD-11 MMS {self.release}: {self.category_count} coded categories "
            f"({self.pickable_count} pickable) of {self.entity_count} entities",
            f"{self.created} new",
            f"{self.refreshed} refreshed",
            f"{self.stubs_replaced} hand-typed stub code(s) replaced by WHO's entry",
        ]
        if self.stub_conflicts:
            parts.append(
                "stub wording contradicted by WHO for: " + ", ".join(sorted(self.stub_conflicts))
            )
        return "; ".join(parts)


def sha256_of(data):
    return hashlib.sha256(data).hexdigest()


def _unquote(value):
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1].replace('""', '"')
    return value


def _flag(value, column):
    if value == "True":
        return True
    if value == "False":
        return False
    if value == "":
        return None
    raise Icd11ImportError(f"{column}: expected True/False, got {value!r}.")


def parse_tabulation(text):
    """
    Parse the simple tabulation text (BOM already removed). Records are
    separated by CRLF; a coding note can contain a bare LF, so the file is
    never split on LF alone.
    """
    records = text.split("\r\n")
    header = records[0].split("\t")
    if tuple(header[: len(COLUMNS)]) != COLUMNS or len(header) != len(COLUMNS) + 1:
        raise Icd11ImportError(
            "Not WHO's ICD-11 simple tabulation layout — header is "
            + ", ".join(header[: len(COLUMNS) + 1])
        )
    if not header[-1].startswith(VERSION_PREFIX):
        raise Icd11ImportError(f"No version in the header (got {header[-1]!r}).")
    version_label = header[-1][len(VERSION_PREFIX) :].strip()
    col = {name: i for i, name in enumerate(COLUMNS)}

    entities = []
    for number, record in enumerate(records[1:], start=2):
        if not record:
            continue
        cells = [_unquote(cell) for cell in record.split("\t")]
        if len(cells) != len(COLUMNS):
            raise Icd11ImportError(
                f"Record {number}: {len(cells)} fields, expected {len(COLUMNS)}."
            )
        entities.append(cells)

    by_foundation = {}
    for cells in entities:
        uri = cells[col["Foundation URI"]]
        if uri:
            by_foundation[uri] = cells

    def block_above(cells):
        seen = set()
        parent = cells[col["Parent"]]
        while parent and parent not in seen:
            seen.add(parent)
            row = by_foundation.get(parent)
            if row is None:
                return ""
            if row[col["ClassKind"]] == "block":
                return row[col["BlockId"]]
            parent = row[col["Parent"]]
        return ""

    categories = []
    codes = set()
    for cells in entities:
        code = cells[col["Code"]]
        if not code:
            continue
        if code in codes:
            raise Icd11ImportError(f"Code {code} appears twice.")
        codes.add(code)
        title_raw = cells[col["Title"]]
        depth = cells[col["DepthInKind"]]
        parent_uri = cells[col["Parent"]]
        parent = by_foundation.get(parent_uri)
        categories.append(
            Icd11Row(
                code=code,
                title=_DEPTH_DASHES.sub("", title_raw).strip(),
                title_raw=title_raw,
                class_kind=cells[col["ClassKind"]],
                depth_in_kind=int(depth) if depth.isdigit() else None,
                is_residual=_flag(cells[col["IsResidual"]], "IsResidual"),
                chapter_no=cells[col["ChapterNo"]],
                is_leaf=_flag(cells[col["isLeaf"]], "isLeaf"),
                primary_tabulation=_flag(
                    cells[col["Primary tabulation"]], "Primary tabulation"
                ),
                foundation_uri=cells[col["Foundation URI"]],
                linearization_uri=cells[col["Linearization URI"]],
                parent_uri=parent_uri,
                coding_note=cells[col["CodingNote"]],
                block_id=block_above(cells),
                parent_code=(
                    parent[col["Code"]]
                    if parent is not None and parent[col["ClassKind"]] == "category"
                    else ""
                ),
            )
        )
    return ParsedRelease(
        version_label=version_label, entity_count=len(entities), categories=categories
    )


def read_release_zip(data, member):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            raw = archive.read(member)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise Icd11ImportError(f"Can't read {member} from the release zip: {exc}") from exc
    return parse_tabulation(raw.decode("utf-8-sig"))


def _same_wording(a, b):
    return " ".join((a or "").split()).casefold() == " ".join((b or "").split()).casefold()


# The IcdCodeIndex fields that come from WHO's row (kept in step on re-import).
WHO_FIELDS = (
    "description",
    "title",
    "title_raw",
    "class_kind",
    "depth_in_kind",
    "is_residual",
    "chapter_no",
    "block_id",
    "is_leaf",
    "primary_tabulation",
    "foundation_uri",
    "linearization_uri",
    "parent_uri",
    "parent_code",
    "coding_note",
    "pickable",
)


def _who_values(row):
    return {
        "description": row.title,
        "title": row.title,
        "title_raw": row.title_raw,
        "class_kind": row.class_kind,
        "depth_in_kind": row.depth_in_kind,
        "is_residual": row.is_residual,
        "chapter_no": row.chapter_no,
        "block_id": row.block_id,
        "is_leaf": row.is_leaf,
        "primary_tabulation": row.primary_tabulation,
        "foundation_uri": row.foundation_uri,
        "linearization_uri": row.linearization_uri,
        "parent_uri": row.parent_uri,
        "parent_code": row.parent_code,
        "coding_note": row.coding_note,
        "pickable": row.pickable,
    }


def expected_hash(release, sha256=None):
    """The hash a release's file must have: the pinned one, or — only for a
    release not pinned here — the one given on the command line."""
    pinned = RELEASES.get(release)
    if pinned is not None:
        if sha256 and sha256.lower() != pinned.sha256:
            raise Icd11ImportError(
                f"Release {release} is pinned to {pinned.sha256}; "
                f"{sha256} can't override it."
            )
        return pinned.sha256
    if not sha256:
        raise Icd11ImportError(
            f"Release {release} is not pinned in RELEASES — give its SHA-256 (--sha256), "
            "taken from the download you checked, not from this file."
        )
    return sha256.lower()


def import_release(
    *,
    release,
    data,
    expected_sha256,
    source_url,
    file_name,
    IcdCodeIndex,
    Icd11Release,
    Icd11ReleaseCode,
    TerminologySyncRun,
    member="SimpleTabulation-ICD-11-MMS-en.txt",
    now=None,
):
    """
    Import one WHO release. Refuses a file whose hash is not `expected_sha256`
    (the refusal is recorded as a FAILED run). Idempotent: running it again
    with the same file changes nothing but the run log.

    - A code not yet known is added (source WHO).
    - A code that was a hand-typed stub becomes WHO's entry: its old wording is
      kept in `stub_description`, and when WHO's title says something else the
      code is flagged `stub_conflict` so diagnoses recorded under the old
      wording are listed for review (icd11_review). No diagnosis is changed.
    - A code already imported from this release is refreshed from the file.
    - A code first imported from another release keeps that release's fields;
      only its membership of this release is recorded.
    """
    now = now or timezone.now()
    actual = sha256_of(data)
    if actual != expected_sha256:
        TerminologySyncRun.objects.create(
            source="ICD11",
            status="FAILED",
            release=release,
            detail=(
                f"Refused {file_name}: SHA-256 {actual} does not match the pinned "
                f"{expected_sha256}. Nothing imported."
            ),
            finished_at=timezone.now(),
        )
        raise Icd11ImportError(
            f"{file_name}: SHA-256 {actual} does not match {expected_sha256}. Not imported."
        )
    parsed = read_release_zip(data, member)
    result = ImportResult(
        release=release,
        sha256=actual,
        entity_count=parsed.entity_count,
        category_count=len(parsed.categories),
        pickable_count=parsed.pickable_count,
    )

    with transaction.atomic():
        existing_release = Icd11Release.objects.filter(pk=release).first()
        if existing_release is not None and existing_release.file_sha256 != actual:
            raise Icd11ImportError(
                f"Release {release} was imported from a different file "
                f"({existing_release.file_sha256}). A release is never replaced in place."
            )
        if existing_release is None:
            Icd11Release.objects.create(
                id=release,
                version_label=parsed.version_label,
                source_url=source_url,
                file_name=file_name,
                file_sha256=actual,
                imported_at=now,
                entity_count=result.entity_count,
                category_count=result.category_count,
                pickable_count=result.pickable_count,
            )

        known = {obj.code: obj for obj in IcdCodeIndex.objects.all()}
        to_create, to_update = [], []
        for row in parsed.categories:
            values = _who_values(row)
            obj = known.get(row.code)
            if obj is None:
                to_create.append(
                    IcdCodeIndex(code=row.code, source=SOURCE_WHO, release_id=release, **values)
                )
                result.created += 1
            elif obj.source != SOURCE_WHO:
                obj.stub_description = obj.description
                obj.stub_conflict = not _same_wording(obj.description, row.title)
                obj.stub_replaced_at = now
                obj.source = SOURCE_WHO
                obj.release_id = release
                for name, value in values.items():
                    setattr(obj, name, value)
                to_update.append(obj)
                result.stubs_replaced += 1
                if obj.stub_conflict:
                    result.stub_conflicts.append(row.code)
            elif obj.release_id == release:
                if any(getattr(obj, name) != value for name, value in values.items()):
                    for name, value in values.items():
                        setattr(obj, name, value)
                    to_update.append(obj)
                    result.refreshed += 1

        IcdCodeIndex.objects.bulk_create(to_create, batch_size=BATCH_SIZE)
        IcdCodeIndex.objects.bulk_update(
            to_update,
            list(WHO_FIELDS)
            + ["source", "release", "stub_description", "stub_conflict", "stub_replaced_at"],
            batch_size=BATCH_SIZE,
        )

        Icd11ReleaseCode.objects.filter(release_id=release).delete()
        Icd11ReleaseCode.objects.bulk_create(
            [
                Icd11ReleaseCode(
                    release_id=release,
                    code_id=row.code,
                    title=row.title,
                    chapter_no=row.chapter_no,
                    block_id=row.block_id,
                    is_residual=row.is_residual,
                    is_leaf=row.is_leaf,
                    linearization_uri=row.linearization_uri,
                    pickable=row.pickable,
                )
                for row in parsed.categories
            ],
            batch_size=BATCH_SIZE,
        )

        TerminologySyncRun.objects.create(
            source="ICD11",
            status="SUCCESS",
            release=release,
            records_synced=result.category_count,
            detail=f"{file_name} (SHA-256 {actual}). " + result.summary(),
            finished_at=timezone.now(),
        )
    return result
