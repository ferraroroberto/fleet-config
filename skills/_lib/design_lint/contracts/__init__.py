"""The `contracts` lens: greppable design.md v2 component-contract checks.

`contracts()` is a thin orchestrator — it builds the shared `_ContractsCtx`
once and runs `_CONTRACT_CHECKS` in numbered order. Each check lives in the
per-concern module its subject belongs to (a11y, controls, modal, nav, icons,
charts, states, typography, vendored_tokens, page_foot, color_scheme, dark_fills, foundations, palette, shadows, gradients, tints, radius, stripes, counters, settings_markup, class_override, js_colors, type_style, color_roles, spacing_step), so adding a design.md rule
means editing one small file and adding one row to the tuple below, not
growing a single 1200-line section.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..css import strip_comments
from ..files import find_vendored_root, is_third_party, read_text, rel
from ..markup import _editor_modals
from ._ctx import _ContractsCtx, _result
from .a11y import (
    _check_desktop_measure,
    _check_focus_visible_ring,
    _check_hit_target,
    _check_hit_target_axis,
    _check_reduced_motion,
    _check_rendered_leg,
    _check_spec_contrast,
)
from .charts import _check_chart_noncolor_cue, _check_chart_tick_budget
from .class_override import _check_vendored_class_override
from .color_roles import _check_color_role
from .color_scheme import _check_color_scheme_follows_theme
from .controls import (
    _check_button_busy,
    _check_button_tiers,
    _check_chevron_placement,
    _check_disclosure_box,
    _check_icon_button_unpainted,
    _check_no_native_checkbox,
    _check_range_tab,
    _check_row_height_scale,
    _check_switch_on_accent,
    _check_text_size,
    _check_theme_toggle,
)
from .counters import _check_padded_counter
from .dark_fills import _check_dark_control_fill
from .feedback import _check_toast_neutral
from .foundations import (
    _check_font_scale,
    _check_font_stack,
    _check_hardcoded_color,
    _check_tile_fill_scope,
    _check_token_values,
    _check_touch_action,
)
from .gradients import _check_decorative_gradient
from .icons import (
    _check_app_icon_family,
    _check_glyph_icons,
    _check_icon_set,
    _check_icon_sizes,
)
from .js_colors import _check_js_color_literal
from .modal import (
    _check_browser_dialog,
    _check_editor_modal_contract,
    _check_native_dialog,
)
from .nav import (
    _check_nav_contract,
    _check_nav_fades,
    _check_nav_tabs,
    _check_status_bar_style,
    _check_viewport_lock,
)
from .page_foot import _check_page_foot
from .palette import _check_palette_role
from .radius import _check_radius_role
from .settings_markup import _check_settings_markup
from .shadows import _check_shadow_layer
from .spacing_step import _check_spacing_step
from .states import _check_async_lifecycle
from .stripes import _check_accent_stripe
from .tints import _check_tint_mix
from .type_style import _check_type_style
from .typography import (
    _check_break_all,
    _check_form_font_inherit,
    _check_uppercase_role,
)
from .vendored_tokens import _check_vendored_tokens

_CONTRACT_CHECKS: Tuple[Callable[["_ContractsCtx"], List[dict]], ...] = (
    _check_focus_visible_ring,
    _check_reduced_motion,
    _check_desktop_measure,
    _check_switch_on_accent,
    _check_toast_neutral,
    _check_icon_button_unpainted,
    _check_no_native_checkbox,
    _check_disclosure_box,
    _check_native_dialog,
    _check_nav_contract,
    _check_icon_sizes,
    _check_viewport_lock,
    _check_status_bar_style,
    _check_button_tiers,
    _check_button_busy,
    _check_theme_toggle,
    _check_text_size,
    _check_range_tab,
    _check_icon_set,
    _check_glyph_icons,
    _check_app_icon_family,
    _check_chevron_placement,
    _check_row_height_scale,
    _check_editor_modal_contract,
    _check_hit_target,
    _check_hit_target_axis,
    _check_chart_tick_budget,
    _check_chart_noncolor_cue,
    _check_async_lifecycle,
    _check_form_font_inherit,
    _check_uppercase_role,
    _check_break_all,
    _check_spec_contrast,
    _check_rendered_leg,
    _check_vendored_tokens,
    _check_page_foot,
    _check_color_scheme_follows_theme,
    _check_dark_control_fill,
    _check_token_values,
    _check_hardcoded_color,
    _check_font_scale,
    _check_font_stack,
    _check_tile_fill_scope,
    _check_touch_action,
    _check_browser_dialog,
    _check_nav_tabs,
    _check_nav_fades,
    _check_palette_role,
    _check_shadow_layer,
    _check_decorative_gradient,
    _check_tint_mix,
    _check_radius_role,
    _check_accent_stripe,
    _check_padded_counter,
    _check_settings_markup,
    _check_vendored_class_override,
    _check_js_color_literal,
    _check_type_style,
    _check_color_role,
    _check_spacing_step,
)

#: Checks that judge what an app adds around the components, so the repo that publishes them has no answer.
_APP_ONLY = frozenset({"desktop-measure", "nav-fades", "vendored-class-override", "vendored-tokens", "token-values",
                       "range-tab"})


def build_ctx(
    root: Path,
    css_files: List[Path],
    html_files: List[Path],
    js_files: List[Path],
    spec_light: Dict[str, str],
    spec_dark: Optional[Dict[str, str]] = None,
    publisher: bool = False,
) -> _ContractsCtx:
    """The shared `_ContractsCtx` every contract set reads, the web-app one
    here and the web-page one in `design_lint.web_page`."""
    def _css_blob(paths: List[Path]) -> str:
        return "\n".join(f"/*FILE {rel(root, p)}*/\n" + strip_comments(read_text(p), "css")
                         for p in paths)

    css_all = _css_blob(css_files)
    # app-authored CSS only. A bundled third-party library's internals are not
    # the adopting app's design choice and can't be fixed there anyway — the
    # reason `find_emoji_sites` already skips them. Leaflet's popup
    # close button is not home-automation's button.
    # `files.is_third_party` states which blob a new contract should read.
    css_own = _css_blob([p for p in css_files if not is_third_party(p)])

    def _markup_blob(paths: List[Path]) -> str:
        return "\n".join(
            f"/*FILE {rel(root, p)}*/\n"
            + strip_comments(read_text(p), "html" if p.suffix == ".html" else "js")
            for p in paths)

    markup_files = html_files + js_files
    markup_all = _markup_blob(markup_files)
    # app-authored markup only, same rule as `css_own` — Leaflet's own
    # layers-control checkbox is not home-automation's checkbox.
    markup_own = _markup_blob([p for p in markup_files if not is_third_party(p)])
    index_files = [p for p in html_files if p.name == "index.html"]
    return _ContractsCtx(
        root=root,
        css_all=css_all,
        css_own=css_own,
        markup_all=markup_all,
        markup_own=markup_own,
        spec_light=spec_light,
        spec_dark=spec_dark,
        html_files=html_files,
        js_files=js_files,
        index_files=index_files,
        vendored_root=find_vendored_root(root),
        modals=_editor_modals(root, html_files),
        css_files=css_files,
        publisher=publisher,
    )


def contracts(
    root: Path,
    css_files: List[Path],
    html_files: List[Path],
    js_files: List[Path],
    spec_light: Dict[str, str],
    spec_dark: Optional[Dict[str, str]] = None,
    publisher: bool = False,
) -> List[dict]:
    """Greppable design.md v2 component-contract checks (focus ring, reduced
    motion, desktop measure, switch on-color, native checkboxes, disclosure
    box, native <dialog>, nav rules, icon-size strays, ...). Thin orchestrator
    over `_CONTRACT_CHECKS`: builds the shared `_ContractsCtx` once, then runs
    each check in numbered order and concatenates its `checks` entries.

    `publisher` judges `_vendored/` as the repo's own files."""
    ctx = build_ctx(root, css_files, html_files, js_files, spec_light, spec_dark, publisher)
    checks: List[dict] = []
    for check_fn in _CONTRACT_CHECKS:
        checks.extend(check_fn(ctx))
    return checks


def without_app_checks(checks: List[dict]) -> List[dict]:
    """`checks` of a publisher run with the app-only rows answered NA.

    Runs after the accepted exceptions, so one written for an app-only check still matches its finding."""
    return [_result(row["id"], "NA", "needs an app around the components") if row["id"] in _APP_ONLY else row
            for row in checks]
