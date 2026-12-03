"""Tests for setting a new project up inside an existing folder (a fresh
clone of an empty repo): `create.CreateOptions.existing_folder`, the
no-overwrite rules in `template_apply` / `_copytree_into`, the rollback that
keeps the user's files, and `.gitignore` merging."""
from __future__ import annotations

from pathlib import Path

import pytest

from alpacka import create, db, gitignore, library, paths, project, templates, universal_bootstrap
from alpacka.template_apply import ApplyContext, FileEntry, TemplateConfig, TreeEntry, apply

GITHUB_GITIGNORE = "# Logs\nlogs\n*.log\nnode_modules/\n"
GIT_CONFIG = (
    "[core]\n\trepositoryformatversion = 0\n"
    '[remote "origin"]\n'
    "\turl = https://user:s3cret@github.com/acme/show.git\n"
    "\tfetch = +refs/heads/*:refs/remotes/origin/*\n"
    '[branch "main"]\n\tremote = origin\n'
)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """An isolated config dir with an initialised library DB."""
    monkeypatch.setattr(paths, "config_root", lambda: tmp_path / "config")
    monkeypatch.setattr(paths, "cache_root", lambda: tmp_path / "cache")
    db.init()
    return tmp_path


@pytest.fixture
def git_calls(monkeypatch):
    """Record git init / remote calls instead of running git."""
    calls: list[tuple[str, Path]] = []
    monkeypatch.setattr(create, "_git_init", lambda folder: calls.append(("init", folder)))
    monkeypatch.setattr(
        create, "_git_add_remote", lambda folder, url: calls.append(("remote", folder))
    )
    return calls


def make_clone(root: Path, name: str = "show") -> Path:
    """What `git clone` of a repo created on GitHub with README, LICENSE and
    a .gitignore leaves behind."""
    folder = root / name
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "config").write_text(GIT_CONFIG, encoding="utf-8")
    (folder / "README.md").write_text("# show\nOur show.\n", encoding="utf-8")
    (folder / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (folder / ".gitignore").write_bytes(GITHUB_GITIGNORE.encode())
    return folder


def opts_for(folder: Path, **kw) -> create.CreateOptions:
    base = dict(
        name=folder.name,
        parent_folder=folder.parent,
        template_name="",
        kind="generic",
        existing_folder=folder,
        launch_after_create=False,
    )
    base.update(kw)
    return create.CreateOptions(**base)


# --- create_project in an existing folder --------------------------------------


def test_sets_up_inside_a_fresh_clone(lib, git_calls):
    folder = make_clone(lib)
    result = create.create_project(opts_for(folder, git_remote_url="https://x/y.git"))

    assert (folder / "alpacka.yml").is_file()
    assert project.load(folder).name == "show"
    assert library.is_registered(folder)
    assert result.row_id == library.list_entries()[0].row_id
    # The clone's own files are untouched.
    assert (folder / "README.md").read_text(encoding="utf-8") == "# show\nOur show.\n"
    assert (folder / "LICENSE").read_text(encoding="utf-8") == "MIT\n"
    assert (folder / ".git" / "config").read_text(encoding="utf-8") == GIT_CONFIG
    # Its repo is used as is: no init, no remote.
    assert git_calls == []
    # The baseline .gitignore is merged in after GitHub's lines.
    text = (folder / ".gitignore").read_text(encoding="utf-8")
    assert text.startswith(GITHUB_GITIGNORE)
    assert gitignore.MERGE_HEADER in text
    assert "alpacka.local.yml" in text.splitlines()
    assert text.count("node_modules/") == 1


def test_existing_folder_without_git_still_gets_git_init(lib, git_calls):
    folder = lib / "plain"
    folder.mkdir()
    create.create_project(opts_for(folder, git_remote_url="https://x/y.git"))
    assert git_calls == [("init", folder.resolve()), ("remote", folder.resolve())]


def test_project_name_can_differ_from_folder_name(lib, git_calls):
    folder = make_clone(lib, "show-repo")
    create.create_project(opts_for(folder, name="Main Show"))
    assert project.load(folder).name == "Main Show"


def test_no_readme_is_added_beside_another_readme(lib, git_calls):
    folder = lib / "repo"
    folder.mkdir()
    (folder / "readme.txt").write_text("hi", encoding="utf-8")
    create.create_project(opts_for(folder))
    assert not (folder / "README.md").exists()


def test_refuses_a_folder_that_is_already_a_project(lib, git_calls):
    folder = make_clone(lib)
    (folder / "alpacka.yml").write_text("name: show\nkind: generic\n", encoding="utf-8")
    with pytest.raises(create.CreateError, match="already an ALPACKA project"):
        create.create_project(opts_for(folder))
    assert (folder / "alpacka.yml").read_text(encoding="utf-8") == "name: show\nkind: generic\n"


def test_refuses_a_missing_folder(lib, git_calls):
    with pytest.raises(create.CreateError, match="does not exist"):
        create.create_project(opts_for(lib / "nope"))
    assert not (lib / "nope").exists()


def test_refuses_a_folder_already_in_the_library(lib, git_calls):
    folder = make_clone(lib)
    library.add(folder)
    with pytest.raises(create.CreateError, match="already in the library"):
        create.create_project(opts_for(folder))
    assert not (folder / "alpacka.yml").exists()


def test_refuses_to_overwrite_an_existing_toe(lib, git_calls):
    tmpl_dir = lib / "tmpl"
    tmpl_dir.mkdir()
    (tmpl_dir / "Base.toe").write_bytes(b"template toe")
    templates.add_user_template("Base", "", str(tmpl_dir / "Base.toe"))
    folder = make_clone(lib)
    (folder / "show.toe").write_bytes(b"precious work")

    with pytest.raises(create.CreateError, match="already exists"):
        create.create_project(opts_for(folder, kind="touchdesigner", template_name="Base"))
    assert (folder / "show.toe").read_bytes() == b"precious work"
    assert not (folder / "alpacka.yml").exists()


def test_td_template_with_overwriting_gitignore_merges_into_the_clones(lib, git_calls):
    """Like acro-td-core: the template replaces .gitignore with
    `overwrite: true`. In a clone, the clone's .gitignore stays and gains
    the template's patterns instead."""
    tmpl_dir = lib / "tmpl"
    (tmpl_dir / "assets").mkdir(parents=True)
    (tmpl_dir / "Base.toe").write_bytes(b"template toe")
    (tmpl_dir / "assets" / "gitignore").write_text(
        "TDLogs/\n{{PROJECT_NAME}}.[0-9]*.toe\n*.mp4\n", encoding="utf-8"
    )
    (tmpl_dir / "assets" / "README.md").write_text("template readme", encoding="utf-8")
    (tmpl_dir / "template.yml").write_text(
        "schema: 1\nname: Base\ntoe: Base.toe\n"
        "files:\n"
        "  - {src: assets/gitignore, dst: .gitignore, overwrite: true, substitute: true}\n"
        "  - {src: assets/README.md, dst: README.md, overwrite: true}\n"
        "substitutions:\n  PROJECT_NAME: \"{{project:name}}\"\n",
        encoding="utf-8",
    )
    templates.add_user_template("Base", "", str(tmpl_dir / "Base.toe"))
    folder = make_clone(lib)

    create.create_project(opts_for(folder, kind="touchdesigner", template_name="Base"))

    assert (folder / "show.toe").read_bytes() == b"template toe"
    assert (folder / "README.md").read_text(encoding="utf-8") == "# show\nOur show.\n"
    lines = (folder / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert lines[: len(GITHUB_GITIGNORE.splitlines())] == GITHUB_GITIGNORE.splitlines()
    assert "show.[0-9]*.toe" in lines and "*.mp4" in lines
    # One ALPACKA block, not one per merge.
    assert lines.count(gitignore.MERGE_HEADER) == 1


def test_failed_create_keeps_the_users_files(lib, git_calls, monkeypatch):
    folder = make_clone(lib)
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

    real_apply = universal_bootstrap.apply

    def apply_then_fail(project_folder, **kw):
        real_apply(project_folder, **kw)  # adds folders + merges .gitignore
        (project_folder / "scratch").mkdir()
        raise OSError("disk full")

    monkeypatch.setattr(create.universal_bootstrap, "apply", apply_then_fail)
    with pytest.raises(create.CreateError, match="disk full"):
        create.create_project(opts_for(folder))

    assert folder.is_dir()
    assert (folder / ".git" / "config").read_text(encoding="utf-8") == GIT_CONFIG
    assert sorted(p.name for p in folder.iterdir()) == sorted([".git", *before])
    for name, data in before.items():
        assert (folder / name).read_bytes() == data  # .gitignore put back too


def test_failed_create_in_a_new_folder_still_removes_it(lib, git_calls, monkeypatch):
    def fail(project_folder, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(create.universal_bootstrap, "apply", fail)
    opts = opts_for(lib / "fresh", existing_folder=None, parent_folder=lib, name="fresh")
    with pytest.raises(create.CreateError):
        create.create_project(opts)
    assert not (lib / "fresh").exists()


# --- template_apply keep ----------------------------------------------------------


def test_overwrite_true_skips_files_the_folder_already_had(tmp_path):
    tdir = tmp_path / "tmpl"
    (tdir / "files" / ".github").mkdir(parents=True)
    (tdir / "files" / "README.md").write_text("template readme")
    (tdir / "files" / "pkg.json").write_text("template pkg")
    (tdir / "files" / ".github" / "ci.yml").write_text("template ci")
    (tdir / "files" / ".github" / "new.yml").write_text("template new")
    config = TemplateConfig(
        config_path=tdir / "template.yml",
        files=[
            FileEntry(src="files/README.md", dst="README.md", overwrite=True),
            FileEntry(src="files/pkg.json", dst="pkg.json", overwrite=True),
        ],
        trees=[TreeEntry(src="files/.github", dst=".github", overwrite=True)],
    )
    proj = tmp_path / "proj"
    (proj / ".github").mkdir(parents=True)
    (proj / "README.md").write_text("mine")
    (proj / "pkg.json").write_text("written earlier by ALPACKA")
    (proj / ".github" / "ci.yml").write_text("my ci")
    ctx = ApplyContext(project_name="Demo", project_folder=proj, toe_file="")

    apply(config, proj, ctx, keep=frozenset({"README.md", ".github"}))

    assert (proj / "README.md").read_text() == "mine"
    assert (proj / ".github" / "ci.yml").read_text() == "my ci"
    assert (proj / ".github" / "new.yml").read_text() == "template new"
    # Not kept → `overwrite: true` works as before.
    assert (proj / "pkg.json").read_text() == "template pkg"


# --- _copytree_into keep ----------------------------------------------------------


def test_folder_template_copy_skips_kept_files(tmp_path):
    src = tmp_path / "src"
    (src / ".github" / "workflows").mkdir(parents=True)
    (src / "app").mkdir()
    (src / "README.md").write_text("template readme")
    (src / ".gitignore").write_text("template ignore")
    (src / ".github" / "workflows" / "ci.yml").write_text("template ci")
    (src / ".github" / "workflows" / "release.yml").write_text("template release")
    (src / "app" / "main.py").write_text("print()")
    dst = tmp_path / "dst"
    (dst / ".github" / "workflows").mkdir(parents=True)
    (dst / "README.md").write_text("mine")
    (dst / ".github" / "workflows" / "ci.yml").write_text("my ci")
    (dst / ".gitignore").write_text("baseline written by ALPACKA")

    create._copytree_into(src, dst, keep=frozenset({"README.md", ".github"}))

    assert (dst / "README.md").read_text() == "mine"
    assert (dst / ".github" / "workflows" / "ci.yml").read_text() == "my ci"
    assert (dst / ".github" / "workflows" / "release.yml").read_text() == "template release"
    assert (dst / "app" / "main.py").read_text() == "print()"
    # ALPACKA's own baseline can still be replaced by the template's.
    assert (dst / ".gitignore").read_text() == "template ignore"


# --- inspect_existing_folder --------------------------------------------------------


def test_inspect_a_fresh_clone(tmp_path):
    folder = make_clone(tmp_path)
    (folder / ".github").mkdir()
    (folder / "Thumbs.db").write_bytes(b"")
    info = create.inspect_existing_folder(folder)
    assert info.exists and info.has_git and not info.is_project
    assert info.other_entries == []
    assert info.looks_empty
    # Credentials in the URL are never shown.
    assert info.origin_url == "https://github.com/acme/show.git"


def test_inspect_lists_what_is_more_than_boilerplate(tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "README").write_text("x")
    (folder / "src").mkdir()
    (folder / "Main.toe").write_bytes(b"")
    info = create.inspect_existing_folder(folder)
    assert info.other_entries == ["Main.toe", "src"]
    assert not info.has_git and not info.looks_empty


def test_inspect_a_project_and_a_missing_folder(tmp_path):
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "alpacka.yml").write_text("name: p\n")
    assert create.inspect_existing_folder(folder).is_project
    assert not create.inspect_existing_folder(folder).looks_empty
    missing = create.inspect_existing_folder(tmp_path / "missing")
    assert not missing.exists and not missing.looks_empty


def test_inspect_a_worktree_git_file(tmp_path):
    folder = tmp_path / "wt"
    folder.mkdir()
    (folder / ".git").write_text("gitdir: ../main/.git/worktrees/wt\n")
    info = create.inspect_existing_folder(folder)
    assert info.has_git and info.origin_url == ""


# --- gitignore merge -------------------------------------------------------------------


def test_merge_keeps_crlf_and_adds_only_missing_patterns(tmp_path):
    target = tmp_path / ".gitignore"
    target.write_bytes(b"node_modules/\r\n*.log\r\n")
    assert gitignore.merge_into(target, "# c\nnode_modules/\n.env\n\n.venv/\n")
    assert target.read_bytes() == (
        b"node_modules/\r\n*.log\r\n\r\n# Added by ALPACKA\r\n.env\r\n.venv/\r\n"
    )


def test_merge_extends_its_own_trailing_block(tmp_path):
    target = tmp_path / ".gitignore"
    target.write_text("a\n")
    gitignore.merge_into(target, "b\n")
    gitignore.merge_into(target, "c\n")
    assert target.read_text() == "a\n\n# Added by ALPACKA\nb\nc\n"


def test_merge_is_a_no_op_when_nothing_is_missing(tmp_path):
    target = tmp_path / ".gitignore"
    target.write_text("a\nb")
    assert not gitignore.merge_into(target, "a\n  b  \n# comment\n")
    assert target.read_text() == "a\nb"


def test_merge_leaves_a_non_utf8_file_alone(tmp_path):
    target = tmp_path / ".gitignore"
    target.write_bytes(b"caf\xe9\n")
    assert not gitignore.merge_into(target, "x\n")
    assert target.read_bytes() == b"caf\xe9\n"
