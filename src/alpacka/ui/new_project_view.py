"""New Project view — full-page editor for creating a new project.

Mounted in the main window's content stack (alongside Library / Templates /
Settings / Edit Details) instead of opening as a modal dialog. The page
has a sticky header with Create / Cancel; the form lives below in a
vertical QScrollArea so templates with a lot of variables / scaffold
inputs (SvelteKit's 10 add-ons, for example) don't overflow the viewport.

Lifecycle:
  - ``reset(app_settings)`` is called each time the view is entered so
    previous state doesn't linger.
  - ``created(CreateResult)`` fires after `create.create_project` returns
    successfully. The MainWindow refreshes the library, optionally fires
    a launch, then switches the stack back to the library.
  - ``cancelled()`` fires when the user backs out.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import create, kinds, settings, td_install, templates
from . import frameless
from .edit_details_view import _CenteredColumnViewport
from .tag_picker_dialog import TagChipBar, TagPickerDialog


_INSTALL_SUBCOMMANDS = {"install", "i", "ci", "add"}
_PM_TOOLS = {"npm", "pnpm", "yarn", "bun"}

# Maximum reading-column width for the form area. Matches Edit Details.
# Wider windows pad the sides; narrower windows let the column shrink.
_CONTENT_MAX_WIDTH = 880

# Display labels for output_mode values — used by the output-mode
# picker's "Default for kind (...)" line.
_OUTPUT_MODE_LABELS = {
    "console": "Console",
    "inline": "Inline",
    "none": "None",
}

# Where the project goes: a new folder made inside a parent folder, or a
# folder that already exists (typically a fresh clone of an empty repo).
_LOCATION_NEW = "new"
_LOCATION_EXISTING = "existing"

# How many of an existing folder's other entries the preview names.
_PREVIEW_ENTRY_LIMIT = 5


def _scaffold_labels(argv: list[str], tmpl) -> tuple[str, str]:
    """Pick a title + heading for the scaffold progress dialog.

    Package-manager install invocations (`npm install`, `pnpm i`, etc.)
    get labelled as "Installing dependencies"; everything else reads as
    "Scaffolding <template>" so the scaffold vs post-install phase is
    obvious.
    """
    head = argv[0] if argv else ""
    subcmd = argv[1] if len(argv) > 1 else ""
    is_install = head in _PM_TOOLS and subcmd in _INSTALL_SUBCOMMANDS
    if is_install:
        return (
            "Installing dependencies",
            f"Running `{head} {subcmd}`...",
        )
    tmpl_name = tmpl.name if tmpl is not None else "template"
    return (
        f"Scaffolding {tmpl_name}",
        f"Running `{head}`...",
    )


class NewProjectView(QWidget):
    """In-stack page for creating a new project."""

    created = Signal(object)  # create.CreateResult
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("newProjectView")
        self._installs: list[settings.TDInstall] = []
        self._app_settings: settings.Settings | None = None
        # Variable name → (decl, widget, source) map for submit-time value
        # collection. Rebuilt every time the template combo changes.
        self._variable_inputs: dict[str, tuple[object, QWidget, str]] = {}
        # The folder field means "parent folder" for a new folder and "the
        # project folder" for an existing one; each location keeps its own
        # text so switching back and forth doesn't lose either.
        self._folder_texts: dict[str, str] = {
            _LOCATION_NEW: "",
            _LOCATION_EXISTING: "",
        }
        self._location = _LOCATION_NEW
        # What's in the picked existing folder (refreshed as it changes).
        self._existing_info: create.ExistingFolderInfo | None = None
        # The name last filled in from an existing folder's name, so a
        # name the user typed themselves is never replaced.
        self._auto_name = ""

        self._build_chrome()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def reset(
        self,
        app_settings: settings.Settings,
        *,
        existing_folder: Path | None = None,
        kind: str | None = None,
    ) -> None:
        """Reinitialize the form for a fresh run.

        `existing_folder` opens the form set up to create the project
        inside that folder (Add Existing hands an empty folder over this
        way); `kind` preselects the project type.
        """
        self._app_settings = app_settings
        self.name_edit.clear()
        self._auto_name = ""
        # Pre-fill the parent folder from settings if the user set one;
        # they can still browse to override per-project. Empty string =
        # "no default" (existing behavior).
        self._folder_texts = {
            _LOCATION_NEW: app_settings.default_parent_folder or "",
            _LOCATION_EXISTING: str(existing_folder) if existing_folder else "",
        }
        self._set_location(
            _LOCATION_EXISTING if existing_folder is not None else _LOCATION_NEW
        )
        self.description_edit.clear()
        self.tag_bar.set_tags([])
        self.folders_check.setChecked(True)
        self.readme_check.setChecked(True)
        self.launch_check.setChecked(True)
        self.git_check.setChecked(True)
        self.git_remote_edit.clear()
        # Default kind → touchdesigner (if available).
        kind_idx = self.kind_combo.findData(kind or kinds.default_kind())
        if kind_idx < 0:
            kind_idx = self.kind_combo.findData(kinds.default_kind())
        if kind_idx >= 0:
            self.kind_combo.setCurrentIndex(kind_idx)
        self._load_installs(app_settings)
        self._on_kind_changed()  # repopulates templates + variables
        self._update_preview()
        self._update_git_subfields()
        # Focus the first field so typing goes somewhere sensible.
        self.name_edit.setFocus()

    # ------------------------------------------------------------------
    # Construction — sticky header + scrollable body
    # ------------------------------------------------------------------

    def _build_chrome(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())

        self._scroll = QScrollArea()
        self._scroll.setObjectName("newProjectScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(self._scroll, stretch=1)

        body = QWidget()
        body.setObjectName("newProjectContent")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(24, 16, 24, 24)
        body_layout.setSpacing(12)

        viewport = _CenteredColumnViewport(body, _CONTENT_MAX_WIDTH)
        viewport.setObjectName("newProjectViewport")
        self._scroll.setWidget(viewport)

        self._build_form(body_layout)
        self._build_variables_section(body_layout)
        self._build_output_section(body_layout)
        self._build_options_section(body_layout)
        self._build_post_create_section(body_layout)
        body_layout.addStretch(1)

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("newProjectHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(24, 14, 24, 14)
        row.setSpacing(8)

        self._title_label = QLabel("New Project")
        self._title_label.setObjectName("sectionHeading")
        row.addWidget(self._title_label)

        row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(lambda _=False: self._on_cancel())
        row.addWidget(cancel_btn)

        self.create_btn = QPushButton("Create")
        self.create_btn.setObjectName("primaryButton")
        self.create_btn.setDefault(True)
        self.create_btn.clicked.connect(lambda _=False: self._on_create())
        row.addWidget(self.create_btn)

        return header

    def _build_form(self, layout: QVBoxLayout) -> None:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("MyProject")
        self.name_edit.textChanged.connect(self._update_preview)
        form.addRow("Name:", self.name_edit)

        form.addRow("Location:", self._build_location_panel())

        self.kind_combo = QComboBox()
        self.kind_combo.setMinimumWidth(280)
        for handler in kinds.all_handlers():
            self.kind_combo.addItem(handler.display_name, userData=handler.name)
        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        form.addRow("Project type:", self.kind_combo)

        self.template_combo = QComboBox()
        self.template_combo.setMinimumWidth(280)
        form.addRow("Template:", self.template_combo)

        self.template_desc = QLabel()
        self.template_desc.setObjectName("templateDescription")
        self.template_desc.setWordWrap(True)
        self.template_combo.currentIndexChanged.connect(self._update_template_desc)
        self.template_combo.currentIndexChanged.connect(self._rebuild_variables)
        form.addRow("", self.template_desc)

        self.version_label = QLabel("TD version:")
        self.version_combo = QComboBox()
        self.version_combo.setMinimumWidth(280)
        form.addRow(self.version_label, self.version_combo)

        self.description_edit = QTextEdit()
        self.description_edit.setPlaceholderText("What is this project about?")
        self.description_edit.setFixedHeight(60)
        form.addRow("Description:", self.description_edit)

        self.tag_bar = TagChipBar()
        self.tag_bar.edit_requested.connect(self._on_edit_tags)
        form.addRow("Tags:", self.tag_bar)

        wrapper = QWidget()
        wrapper.setLayout(form)
        layout.addWidget(wrapper)

    def _build_location_panel(self) -> QFrame:
        """New-vs-existing folder choice, boxed together with the folder
        field and path preview it controls, so it's clear the radios
        change what that field means."""
        panel = QFrame()
        panel.setObjectName("locationPanel")
        box = QVBoxLayout(panel)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(10)

        radios = QHBoxLayout()
        radios.setContentsMargins(0, 0, 0, 0)
        radios.setSpacing(24)
        self.location_new_radio = QRadioButton("Create a new folder")
        self.location_existing_radio = QRadioButton(
            "Use an existing folder (e.g. a repo you just cloned)"
        )
        self.location_new_radio.setChecked(True)
        self._location_radios = {
            _LOCATION_NEW: self.location_new_radio,
            _LOCATION_EXISTING: self.location_existing_radio,
        }
        for location, radio in self._location_radios.items():
            radio.toggled.connect(
                lambda checked, loc=location: checked and self._on_location_changed(loc)
            )
            radios.addWidget(radio)
        radios.addStretch(1)
        box.addLayout(radios)

        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(6)
        self.folder_label = QLabel("Parent folder:")
        folder_row.addWidget(self.folder_label)
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Choose parent folder...")
        self.folder_edit.textChanged.connect(self._on_folder_changed)
        folder_row.addWidget(self.folder_edit, stretch=1)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(browse)
        box.addLayout(folder_row)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("pathPreview")
        self.preview_label.setWordWrap(True)
        # Hug the folder row; any spare height the form hands a wrapped
        # label goes below the text, not above it.
        self.preview_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        box.addWidget(self.preview_label)
        return panel

    def _build_variables_section(self, layout: QVBoxLayout) -> None:
        # Rebuilt every time the template changes (see _rebuild_variables).
        # Kept hidden when the selected template declares no variables.
        self.variables_heading = QLabel("Variables")
        self.variables_heading.setObjectName("tertiaryHeading")
        self.variables_heading.setVisible(False)
        layout.addWidget(self.variables_heading)

        self.variables_container = QWidget()
        self._variables_layout = QVBoxLayout(self.variables_container)
        self._variables_layout.setContentsMargins(0, 0, 0, 0)
        self._variables_layout.setSpacing(6)
        self.variables_container.setVisible(False)
        layout.addWidget(self.variables_container)

    def _build_output_section(self, layout: QVBoxLayout) -> None:
        """Output-mode picker — hidden for TD projects.

        The first combo entry is "Default for kind (...)" with userData=""
        meaning "don't write output_mode to alpacka.yml". The displayed
        kind label is refreshed on kind change so the user always sees
        what the default would resolve to right now.
        """
        self.output_heading = QLabel("Output")
        self.output_heading.setObjectName("tertiaryHeading")
        layout.addWidget(self.output_heading)

        hint = QLabel(
            "Where Launch routes stdout/stderr. \"Console\" opens a real "
            "OS terminal. \"Inline\" streams output into a window inside "
            "ALPACKA. \"None\" launches silently."
        )
        hint.setObjectName("pathPreview")
        hint.setWordWrap(True)
        self.output_hint = hint
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.output_mode_combo = QComboBox()
        self.output_mode_combo.setMinimumWidth(280)
        # First item is the kind-default sentinel; userData "" means
        # "leave output_mode unset on disk".
        self.output_mode_combo.addItem("Default for kind", "")
        self.output_mode_combo.addItem("Console — separate terminal", "console")
        self.output_mode_combo.addItem("Inline — captured in ALPACKA", "inline")
        self.output_mode_combo.addItem("None — silent", "none")
        form.addRow("Output mode:", self.output_mode_combo)

        wrapper = QWidget()
        wrapper.setLayout(form)
        self.output_form_wrapper = wrapper
        layout.addWidget(wrapper)

    def _refresh_output_default_label(self) -> None:
        """Rewrite the first combo entry to show the current kind's default.

        Called from `_on_kind_changed` so a user who picks "Default for
        kind" sees what mode they'd actually get for the selected kind.
        Also toggles the whole section's visibility (hidden for TD).
        """
        kind_name = self.kind_combo.currentData() or kinds.default_kind()
        is_td = kind_name == kinds.default_kind()
        self.output_heading.setVisible(not is_td)
        self.output_hint.setVisible(not is_td)
        self.output_form_wrapper.setVisible(not is_td)
        if is_td:
            return
        handler = kinds.get(kind_name)
        kind_default = getattr(handler, "default_output_mode", "none")
        label = _OUTPUT_MODE_LABELS.get(kind_default, kind_default)
        self.output_mode_combo.setItemText(0, f"Default for kind ({label})")

    def _build_options_section(self, layout: QVBoxLayout) -> None:
        options_heading = QLabel("Options")
        options_heading.setObjectName("tertiaryHeading")
        layout.addWidget(options_heading)

        box = QVBoxLayout()
        # Looser stack between the toggles so each one reads as a
        # discrete choice rather than a dense block.
        box.setSpacing(10)

        self.folders_check = QCheckBox(
            "Create basic folder structure (scripts/, content/, tox/, TDLogs/)"
        )
        self.folders_check.setChecked(True)
        box.addWidget(self.folders_check)

        self.readme_check = QCheckBox("Create README.md")
        self.readme_check.setChecked(True)
        box.addWidget(self.readme_check)

        # Visible when the selected kind produces install steps
        # (Python: venv + pip install; NodeJS: pm install). Toggled
        # via `_refresh_install_check` on kind change.
        self.install_check = QCheckBox("Install dependencies after create")
        self.install_check.setChecked(True)
        self.install_check.setVisible(False)
        # Whether the selected template is trusted to run its install
        # scripts by default (built-in or none); see _refresh_install_check.
        self._install_trusted = True
        box.addWidget(self.install_check)

        self.git_check = QCheckBox("Initialize git repository")
        self.git_check.setChecked(True)
        self.git_check.toggled.connect(self._update_git_subfields)
        box.addWidget(self.git_check)

        self.git_remote_row = QWidget()
        remote_layout = QHBoxLayout(self.git_remote_row)
        remote_layout.setContentsMargins(24, 0, 0, 0)
        remote_layout.setSpacing(6)
        remote_label = QLabel("Remote URL:")
        remote_label.setObjectName("pathPreview")
        remote_layout.addWidget(remote_label)
        self.git_remote_edit = QLineEdit()
        self.git_remote_edit.setPlaceholderText(
            "https://github.com/you/repo.git (optional)"
        )
        remote_layout.addWidget(self.git_remote_edit, stretch=1)
        box.addWidget(self.git_remote_row)

        # Replaces the two git controls above when the project goes into
        # an existing folder that's already a repo (a clone): ALPACKA
        # leaves that repo as it is.
        self.git_existing_label = QLabel()
        self.git_existing_label.setObjectName("pathPreview")
        self.git_existing_label.setWordWrap(True)
        self.git_existing_label.setVisible(False)
        box.addWidget(self.git_existing_label)

        wrapper = QWidget()
        wrapper.setLayout(box)
        layout.addWidget(wrapper)

    def _build_post_create_section(self, layout: QVBoxLayout) -> None:
        """The "after we click Create" beat — distinct from Options.

        Pulled out of the main Options group so it reads as the final
        step ("…and then launch") rather than another setup toggle.
        Label updates with the selected kind via `_on_kind_changed`.
        """
        heading = QLabel("After create")
        heading.setObjectName("tertiaryHeading")
        layout.addWidget(heading)

        box = QVBoxLayout()
        box.setSpacing(10)

        self.launch_check = QCheckBox("Launch TouchDesigner after create")
        self.launch_check.setChecked(True)
        box.addWidget(self.launch_check)

        wrapper = QWidget()
        wrapper.setLayout(box)
        layout.addWidget(wrapper)

    # ------------------------------------------------------------------
    # Population / reactions
    # ------------------------------------------------------------------

    def _load_installs(self, app_settings: settings.Settings) -> None:
        # Prefer live detection; fall back to cached settings if scan returns empty.
        detected = td_install.detect()
        self._installs = detected or list(app_settings.td_installs)

        self.version_combo.clear()
        if not self._installs:
            self.version_combo.addItem(
                "(no TD installation detected)", userData=None
            )
            # Only disable Create for TD kind; non-TD kinds don't need TD.
            if (self.kind_combo.currentData() or kinds.default_kind()) == kinds.default_kind():
                self.create_btn.setEnabled(False)
            return

        self.create_btn.setEnabled(True)
        default = app_settings.default_td_install
        default_index = 0
        for i, inst in enumerate(self._installs):
            self.version_combo.addItem(f"TouchDesigner {inst.version}", userData=inst)
            if inst.version == default:
                default_index = i
        self.version_combo.setCurrentIndex(default_index)

    def _load_templates(self) -> None:
        self.template_combo.clear()
        self.template_combo.addItem("None / minimal", userData=None)
        current_kind = self.kind_combo.currentData() or kinds.default_kind()
        for tmpl in templates.list_all(kind=current_kind):
            label = tmpl.name
            if tmpl.builtin:
                label += " (built-in)"
            if not tmpl.source_exists:
                label += "  ⚠ source missing"
            self.template_combo.addItem(label, userData=tmpl)
        if self.template_combo.count() > 1:
            self.template_combo.setCurrentIndex(1)
        self._update_template_desc()

    def _on_kind_changed(self) -> None:
        kind_name = self.kind_combo.currentData() or kinds.default_kind()
        handler = kinds.get(kind_name)

        self._load_templates()
        self._refresh_output_default_label()
        self._refresh_install_check()

        show_version = (
            handler.supports_versions and kind_name == kinds.default_kind()
        )
        self.version_label.setVisible(show_version)
        self.version_combo.setVisible(show_version)

        folder_list = ", ".join(handler.universal_folders)
        if folder_list:
            self.folders_check.setText(
                f"Create basic folder structure ({folder_list})"
            )
            self.folders_check.setVisible(True)
        else:
            self.folders_check.setVisible(False)

        self.launch_check.setText(f"Launch {handler.display_name} after create")
        # The path preview names the .toe for TouchDesigner only.
        self._update_preview()

        # Re-enable Create if switching away from TD with no install.
        if self._app_settings is not None and not self._installs:
            if kind_name == kinds.default_kind():
                self.create_btn.setEnabled(False)
            else:
                self.create_btn.setEnabled(True)

    def _rebuild_variables(self) -> None:
        while self._variables_layout.count():
            item = self._variables_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._variable_inputs = {}

        tmpl = self.template_combo.currentData()
        scaffold_inputs, variable_decls = self._template_inputs(tmpl)

        # The install checkbox is keyed off the selected kind, not the
        # template — `_refresh_install_check` is called from
        # `_on_kind_changed` so this keeps in sync as the user picks
        # different kinds. The line here is defensive in case the
        # template change races ahead of a kind-change event.
        self._refresh_install_check()

        if not scaffold_inputs and not variable_decls:
            self.variables_heading.setVisible(False)
            self.variables_container.setVisible(False)
            return

        if scaffold_inputs and variable_decls:
            self.variables_heading.setText("Template options")
        elif scaffold_inputs:
            self.variables_heading.setText("Scaffold options")
        else:
            self.variables_heading.setText("Variables")

        if scaffold_inputs:
            if variable_decls:
                sub = QLabel("Scaffold options")
                sub.setObjectName("pathPreview")
                self._variables_layout.addWidget(sub)
            self._variables_layout.addWidget(
                self._build_variable_form(scaffold_inputs, source="scaffold")
            )
        if variable_decls:
            if scaffold_inputs:
                sub = QLabel("Runtime variables (persisted in alpacka.yml)")
                sub.setObjectName("pathPreview")
                self._variables_layout.addWidget(sub)
            self._variables_layout.addWidget(
                self._build_variable_form(variable_decls, source="runtime")
            )

        self.variables_heading.setVisible(True)
        self.variables_container.setVisible(True)

    def _build_variable_form(self, decls: list, *, source: str) -> QWidget:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(8)
        for decl in decls:
            label_text = decl.prompt or decl.name
            widget = self._make_variable_input(decl)
            form.addRow(f"{label_text}:", widget)
            if decl.description:
                hint = QLabel(decl.description)
                hint.setObjectName("pathPreview")
                hint.setWordWrap(True)
                form.addRow("", hint)
            self._variable_inputs[decl.name] = (decl, widget, source)
        wrapper = QWidget()
        wrapper.setLayout(form)
        return wrapper

    def _refresh_install_check(self) -> None:
        """Show the install checkbox iff the selected kind produces install steps.

        Driven by `KindHandler.produces_install_steps` (a class
        attribute) so we don't have to materialize a project folder
        before deciding visibility. The checkbox label includes the
        kind so the user knows what's about to run.
        """
        kind_name = self.kind_combo.currentData() or kinds.default_kind()
        handler = kinds.get(kind_name)
        if getattr(handler, "produces_install_steps", False):
            self.install_check.setText(
                f"Install dependencies after create ({handler.display_name})"
            )
            self.install_check.setVisible(True)
            # Installing runs the template's own package scripts (pip /
            # npm). Built-in templates are known; for anyone else's
            # template that's opt-in.
            tmpl = self.template_combo.currentData()
            trusted = tmpl is None or bool(getattr(tmpl, "builtin", False))
            if trusted != self._install_trusted:
                self._install_trusted = trusted
                self.install_check.setChecked(trusted)
            self.install_check.setToolTip(
                "" if trusted else
                "Runs this template's install scripts (pip / npm). Only tick "
                "it if you trust where the template came from."
            )
        else:
            self.install_check.setVisible(False)

    def _template_inputs(self, tmpl) -> tuple[list, list]:
        if tmpl is None or not tmpl.source_exists:
            return [], []
        try:
            from .. import template_apply
            config = template_apply.resolve_config(
                Path(tmpl.toe_path), trusted=bool(getattr(tmpl, "builtin", False))
            )
        except Exception:  # noqa: BLE001
            return [], []
        if config is None:
            return [], []
        scaffold_inputs = list(config.scaffold.inputs) if config.scaffold else []
        return scaffold_inputs, list(config.variables)

    def _make_variable_input(self, decl) -> QWidget:
        var_type = (decl.type or "string").lower()

        if var_type == "enum":
            combo = QComboBox()
            combo.setMinimumWidth(220)
            for opt in decl.options:
                combo.addItem(opt["label"], userData=opt["value"])
            default = decl.default
            if default is not None:
                idx = combo.findData(str(default))
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            return combo

        if var_type == "multiselect":
            panel = QWidget()
            box = QVBoxLayout(panel)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            defaults: set[str] = set()
            raw_default = decl.default
            if isinstance(raw_default, (list, tuple)):
                defaults = {str(v) for v in raw_default}
            elif isinstance(raw_default, str) and raw_default:
                defaults = {
                    v.strip() for v in raw_default.split(",") if v.strip()
                }
            for opt in decl.options:
                cb = QCheckBox(opt["label"])
                cb.setProperty("optionValue", opt["value"])
                cb.setChecked(opt["value"] in defaults)
                box.addWidget(cb)
            return panel

        if var_type == "bool":
            cb = QCheckBox()
            cb.setChecked(bool(decl.default))
            return cb

        if var_type == "int":
            spin = QSpinBox()
            spin.setRange(-1_000_000, 1_000_000)
            try:
                spin.setValue(int(decl.default or 0))
            except (TypeError, ValueError):
                spin.setValue(0)
            return spin

        if var_type == "float":
            dspin = QDoubleSpinBox()
            dspin.setRange(-1e9, 1e9)
            dspin.setDecimals(4)
            try:
                dspin.setValue(float(decl.default or 0))
            except (TypeError, ValueError):
                dspin.setValue(0.0)
            return dspin

        edit = QLineEdit()
        edit.setText("" if decl.default is None else str(decl.default))
        return edit

    def _read_variable_values(self) -> tuple[dict[str, object], dict[str, object]]:
        scaffold_values: dict[str, object] = {}
        runtime_values: dict[str, object] = {}
        for name, (decl, widget, source) in self._variable_inputs.items():
            var_type = (decl.type or "string").lower()
            if var_type == "enum" and isinstance(widget, QComboBox):
                value = widget.currentData() or widget.currentText()
            elif var_type == "multiselect":
                picked: list[str] = []
                for cb in widget.findChildren(QCheckBox):
                    if cb.isChecked():
                        picked.append(str(cb.property("optionValue")))
                value = picked
            elif var_type == "bool" and isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif var_type == "int" and isinstance(widget, QSpinBox):
                value = widget.value()
            elif var_type == "float" and isinstance(widget, QDoubleSpinBox):
                value = widget.value()
            elif isinstance(widget, QLineEdit):
                value = widget.text()
            else:
                value = decl.default
            if source == "scaffold":
                scaffold_values[name] = value
            else:
                runtime_values[name] = value
        return scaffold_values, runtime_values

    def _make_scaffold_runner(self):
        def runner(argv, cwd):
            from .scaffold_progress_dialog import ScaffoldProgressDialog
            tmpl = self.template_combo.currentData()
            argv_list = list(argv)
            title, heading = _scaffold_labels(argv_list, tmpl)
            # Scaffold dialog parents off the top-level window so it
            # centers properly regardless of where the view sits.
            dlg = ScaffoldProgressDialog(
                title=title,
                heading=heading,
                argv=argv_list,
                cwd=Path(cwd),
                parent=self.window(),
            )
            dlg.exec()
            if dlg.was_cancelled:
                return None
            return dlg.exit_code
        return runner

    def _update_template_desc(self) -> None:
        tmpl = self.template_combo.currentData()
        if tmpl is None:
            self.template_desc.setText("")
            return
        pieces = [tmpl.description]
        if not tmpl.source_exists:
            pieces.append(
                f"[Source missing on disk: {tmpl.toe_path or '(no path)'}]"
            )
        else:
            pieces.append(f"Source: {tmpl.toe_path}")
        self.template_desc.setText("\n".join(p for p in pieces if p))

    def _browse_folder(self) -> None:
        current = self.folder_edit.text().strip()
        start = current if current and Path(current).is_dir() else str(Path.home())
        title = (
            "Choose the folder to set the project up in"
            if self._location == _LOCATION_EXISTING
            else "Choose parent folder"
        )
        chosen = QFileDialog.getExistingDirectory(self, title, start)
        if chosen:
            self.folder_edit.setText(chosen)

    # --- Location (new folder vs existing folder) ---

    def _set_location(self, location: str) -> None:
        """Switch the location without stashing the outgoing folder text."""
        radio = self._location_radios.get(location, self.location_new_radio)
        for r in self._location_radios.values():
            r.blockSignals(True)
        radio.setChecked(True)
        for r in self._location_radios.values():
            r.blockSignals(False)
        self._location = location
        self._apply_location()

    def _on_location_changed(self, location: str) -> None:
        if location == self._location:
            return
        # Keep what was typed for the location we're leaving.
        self._folder_texts[self._location] = self.folder_edit.text()
        self._location = location
        self._apply_location()

    def _apply_location(self) -> None:
        existing = self._location == _LOCATION_EXISTING
        self.folder_label.setText("Folder:" if existing else "Parent folder:")
        self.folder_edit.setPlaceholderText(
            "Choose the folder to set the project up in..."
            if existing
            else "Choose parent folder..."
        )
        # Fires _on_folder_changed → preview + git controls. Setting the
        # same text emits nothing, so refresh explicitly as well.
        self.folder_edit.setText(self._folder_texts.get(self._location, ""))
        self._on_folder_changed()

    def _on_folder_changed(self) -> None:
        text = self.folder_edit.text().strip()
        if self._location == _LOCATION_EXISTING and text:
            folder = Path(text)
            self._existing_info = create.inspect_existing_folder(folder)
            # Name the project after its folder unless the user typed a
            # name of their own.
            current = self.name_edit.text().strip()
            if folder.name and (not current or current == self._auto_name):
                self._auto_name = folder.name
                self.name_edit.setText(folder.name)
        else:
            self._existing_info = None
        self._update_preview()
        self._update_git_subfields()

    def _existing_has_git(self) -> bool:
        info = self._existing_info
        return (
            self._location == _LOCATION_EXISTING
            and info is not None
            and info.exists
            and info.has_git
        )

    def _update_preview(self) -> None:
        name = self.name_edit.text().strip() or "MyProject"
        folder_text = self.folder_edit.text().strip()
        kind_name = self.kind_combo.currentData() or kinds.default_kind()
        is_td = kind_name == kinds.default_kind()

        if self._location == _LOCATION_EXISTING:
            self.preview_label.setText(
                self._existing_preview(folder_text, name, is_td)
            )
            return

        if not folder_text:
            self.preview_label.setText("Pick a parent folder to see the full path.")
            return
        if is_td:
            full = Path(folder_text) / name / f"{name}.toe"
            self.preview_label.setText(f"Will create: {full}")
        else:
            full = Path(folder_text) / name
            self.preview_label.setText(f"Will create: {full}/alpacka.yml")

    def _existing_preview(self, folder_text: str, name: str, is_td: bool) -> str:
        if not folder_text:
            return "Pick the folder to set the project up in, such as a repo you just cloned."
        info = self._existing_info
        folder = Path(folder_text)
        if info is None or not info.exists:
            return "⚠ That folder doesn't exist."
        if info.is_project:
            return (
                "⚠ This folder is already an ALPACKA project. "
                "Use Add Existing to bring it into the library."
            )
        if is_td:
            lines = [f"Will create: {folder / f'{name}.toe'}"]
        else:
            lines = [f"Will create: {folder / 'alpacka.yml'}"]
        if info.has_git:
            repo = "Keeps the folder's git repository"
            if info.origin_url:
                repo += f" (origin: {info.origin_url})"
            lines.append(repo + ".")
        if info.other_entries:
            shown = ", ".join(info.other_entries[:_PREVIEW_ENTRY_LIMIT])
            extra = len(info.other_entries) - _PREVIEW_ENTRY_LIMIT
            if extra > 0:
                shown += f" and {extra} more"
            lines.append(
                f"⚠ Already holds {shown}. Nothing in the folder is overwritten."
            )
        return "\n".join(lines)

    def _on_edit_tags(self) -> None:
        result = TagPickerDialog.pick(self, self.tag_bar.tags())
        if result is not None:
            self.tag_bar.set_tags(result)

    def _update_git_subfields(self) -> None:
        # An existing folder that's already a repo keeps its own git setup,
        # so the init / remote controls give way to a note saying so.
        existing_git = self._existing_has_git()
        self.git_check.setVisible(not existing_git)
        self.git_remote_row.setVisible(not existing_git)
        self.git_existing_label.setVisible(existing_git)
        if existing_git:
            info = self._existing_info
            note = "Uses the folder's own git repository"
            if info is not None and info.origin_url:
                note += f" (origin: {info.origin_url})"
            self.git_existing_label.setText(note + ". ALPACKA doesn't change it.")
        enabled = self.git_check.isChecked()
        self.git_remote_row.setEnabled(enabled)
        self.git_remote_edit.setEnabled(enabled)

    # ------------------------------------------------------------------
    # Create / Cancel
    # ------------------------------------------------------------------

    def _on_create(self) -> None:
        name = self.name_edit.text().strip()
        parent = self.folder_edit.text().strip()
        tmpl = self.template_combo.currentData()
        kind_name = self.kind_combo.currentData() or kinds.default_kind()

        existing = self._location == _LOCATION_EXISTING

        if not name:
            frameless.warning(self, "Missing field", "Project name is required.")
            return
        if not parent:
            frameless.warning(
                self,
                "Missing field",
                "Folder is required." if existing else "Parent folder is required.",
            )
            return
        if kind_name == kinds.default_kind():
            if tmpl is None:
                frameless.warning(
                    self,
                    "Missing field",
                    "A TouchDesigner project needs a template to start from.",
                )
                return
            install = self.version_combo.currentData()
            if install is None:
                frameless.warning(
                    self,
                    "No TD installed",
                    "TouchDesigner is required to launch projects. Install TD first.",
                )
                return
            td_version = install.version
            td_major = install.major
        else:
            td_version = ""
            td_major = ""

        if existing and not self._confirm_existing_folder(Path(parent)):
            return

        tags = self.tag_bar.tags()

        scaffold_values, runtime_values = self._read_variable_values()

        opts = create.CreateOptions(
            name=name,
            # For an existing folder the engine works in `existing_folder`
            # and ignores the parent; pass its real parent anyway.
            parent_folder=Path(parent).parent if existing else Path(parent),
            existing_folder=Path(parent) if existing else None,
            template_name=tmpl.name if tmpl is not None else "",
            kind=kind_name,
            td_version=td_version,
            td_major=td_major,
            description=self.description_edit.toPlainText().strip(),
            tags=tags,
            variables=runtime_values,
            scaffold_values=scaffold_values,
            scaffold_runner=self._make_scaffold_runner(),
            install_dependencies=(
                self.install_check.isVisible()
                and self.install_check.isChecked()
            ),
            create_folders=self.folders_check.isChecked(),
            create_readme=self.readme_check.isChecked(),
            init_git=self.git_check.isChecked(),
            git_remote_url=(
                self.git_remote_edit.text().strip()
                if self.git_check.isChecked()
                else ""
            ),
            launch_after_create=self.launch_check.isChecked(),
            # TD section is hidden — read combo unconditionally; for TD
            # the empty default is harmless (TD goes through silent
            # regardless of the persisted value).
            output_mode=str(self.output_mode_combo.currentData() or ""),
        )

        try:
            result = create.create_project(opts)
        except create.CreateError as exc:
            frameless.critical(self, "Could not create project", str(exc))
            return

        self.created.emit(result)

    def _confirm_existing_folder(self, folder: Path) -> bool:
        """Ask before setting a project up in a folder with more than repo
        boilerplate in it. Folders that can't be used at all (missing,
        already a project) fall through to the engine's own error."""
        info = create.inspect_existing_folder(folder)
        if not info.exists or info.is_project or not info.other_entries:
            return True
        shown = "\n".join(f"  • {n}" for n in info.other_entries[:10])
        extra = len(info.other_entries) - 10
        if extra > 0:
            shown += f"\n  • and {extra} more"
        return frameless.question(
            self,
            "Folder isn't empty",
            f"{folder} already holds:\n\n{shown}\n\n"
            "ALPACKA adds the project around these and doesn't overwrite "
            "any of them. Template files with the same names are skipped.\n\n"
            "Set the project up here anyway?",
            yes="Set Up Here",
            no="Cancel",
        )

    def _on_cancel(self) -> None:
        self.cancelled.emit()
