"""Action tree editing, overlays, single-step testing, and window alignment controller."""

from __future__ import annotations

import os
import uuid
from typing import TYPE_CHECKING, Any

from stepwise.core.models import ActionItem, ImageCondition
from stepwise.ui.strings import Strings

if TYPE_CHECKING:
    from stepwise.ui.main_window import MainWindow


class MacroEditController:
    """Coordinate step CRUD, clipboard, capture overlays, testing, and window bounds."""

    def __init__(self, window: MainWindow) -> None:
        self._win = window

    # --- Selection & Properties -----------------------------------------------

    def on_action_selected(self, action: ActionItem | None) -> None:
        w = self._win
        if w.prop_panel._current_action is not action:
            w._flush_property_undo()
            w.prop_panel.set_action(action)

    def on_property_changed(self) -> None:
        w = self._win
        w.action_tree.rebuild_tree()
        w._update_window_title()
        w._prop_undo_timer.start()

    def shortcut_target(self, supported_types: tuple[str, ...], hint: str) -> bool:
        w = self._win
        if w._is_running or w._step_test_pending:
            w.status_bar.showMessage(Strings.SHORTCUT_BLOCKED_RUNNING, 3000)
            return False
        act = w.prop_panel._current_action
        if act is None or act.type not in supported_types:
            w.status_bar.showMessage(hint, 3000)
            return False
        return True

    def on_pick_shortcut(self) -> None:
        w = self._win
        if w._shortcut_target(("click",), Strings.SHORTCUT_PICK_UNSUPPORTED):
            w._trigger_pick_overlay()

    def on_capture_shortcut(self) -> None:
        w = self._win
        if w._shortcut_target(
            ("click_image", "wait_image", "wait_image_gone"),
            Strings.SHORTCUT_CAPTURE_UNSUPPORTED,
        ):
            w._trigger_capture_overlay()

    # --- Add / Move / Group / Clipboard / Delete ------------------------------

    def add_quick_action(self, act_type: str) -> None:
        w = self._win
        sec_name, parent, idx = w.action_tree.get_current_insertion_target()
        w._on_request_add_action(act_type, sec_name, idx, parent)

    def on_request_add_action(
        self, act_type: str, section: str, index: int, parent: ActionItem | None = None
    ) -> None:
        w = self._win
        if section not in ("setup", "per_row", "cleanup"):
            return
        if parent is not None:
            location = w._current_macro.find_action_location(parent)
            if parent.type != "group" or location is None or location.section != section:
                return
            if act_type == "group":
                parent = None
                index = location.index + 1
        w._record_undo_state()
        if act_type == "group":
            new_act = ActionItem(type="group", name=Strings.GROUP_DEFAULT_NAME, enabled=True)
        elif act_type == "type_text":
            default_mode = getattr(w._current_macro.settings, "type_mode", "paste") or "paste"
            new_act = ActionItem(type=act_type, enabled=True, mode=default_mode)
        else:
            new_act = ActionItem(type=act_type, enabled=True)
        target_list = parent.items if parent is not None else getattr(w._current_macro, section)
        idx = min(max(0, index), len(target_list))
        target_list.insert(idx, new_act)
        w.action_tree.rebuild_tree(select_id=new_act.id)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(
            Strings.STATUS_ADDED_STEP.format(type=act_type, section=section.upper())
        )

    def on_request_move_section(self, action: ActionItem, target_section: str) -> None:
        w = self._win
        location = w._current_macro.find_action_location(action)
        if location is None or target_section not in ("setup", "per_row", "cleanup"):
            return
        w._record_undo_state()
        location.items.pop(location.index)
        target_list = getattr(w._current_macro, target_section)
        target_list.append(action)
        w.action_tree.rebuild_tree(select_id=action.id)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(
            Strings.STATUS_MOVED_SECTION.format(section=target_section.upper())
        )

    def on_request_group_actions(self, actions: list[ActionItem]) -> None:
        w = self._win
        if not actions:
            return
        locs = []
        for act in actions:
            if act.type == "group":
                return
            loc = w._current_macro.find_action_location(act)
            if loc is None or loc.parent is not None:
                return
            locs.append((loc, act))
        sections = {loc.section for loc, _ in locs}
        if len(sections) != 1:
            return
        w._record_undo_state()
        section = next(iter(sections))
        target_list = getattr(w._current_macro, section)
        first_idx = min(loc.index for loc, _ in locs)
        selected_set = {id(act) for _, act in locs}
        grouped_items = [it for it in target_list if id(it) in selected_set]
        remaining = [it for it in target_list if id(it) not in selected_set]
        group_act = ActionItem(
            type="group",
            name=Strings.GROUP_DEFAULT_NAME,
            enabled=True,
            items=grouped_items,
        )
        remaining.insert(first_idx, group_act)
        setattr(w._current_macro, section, remaining)
        w.action_tree.rebuild_tree(select_id=group_act.id)
        w._sync_property_undo_baseline()
        w._update_window_title()

    def on_request_ungroup_action(self, group: ActionItem) -> None:
        w = self._win
        if group.type != "group":
            return
        loc = w._current_macro.find_action_location(group)
        if loc is None:
            return
        w._record_undo_state()
        children = list(group.items)
        if not group.enabled:
            for child in children:
                child.enabled = False
        loc.items.pop(loc.index)
        for offset, child in enumerate(children):
            loc.items.insert(loc.index + offset, child)
        select_ids = [c.id for c in children] if children else None
        w.action_tree.rebuild_tree(select_id=select_ids)
        w._sync_property_undo_baseline()
        w._update_window_title()

    def on_request_reorder_action(
        self,
        action_or_actions: ActionItem | list[ActionItem],
        target_section: str,
        target_parent: ActionItem | None,
        target_index: int,
    ) -> None:
        w = self._win
        if target_section not in ("setup", "per_row", "cleanup"):
            return
        actions = (
            list(action_or_actions)
            if isinstance(action_or_actions, list)
            else [action_or_actions]
        )
        if not actions:
            return
        if target_parent is not None:
            if (
                any(act.type == "group" or act is target_parent for act in actions)
                or target_parent.type != "group"
            ):
                return
            p_loc = w._current_macro.find_action_location(target_parent)
            if p_loc is None or p_loc.section != target_section:
                return
            dest_list = target_parent.items
        else:
            dest_list = getattr(w._current_macro, target_section)

        src_locs = []
        for act in actions:
            loc = w._current_macro.find_action_location(act)
            if loc is None:
                return
            src_locs.append((loc, act))

        w._flush_property_undo()
        before_snapshot = w._current_macro.to_dict()

        preceding_in_dest = sum(
            1 for loc, _ in src_locs if loc.items is dest_list and loc.index < target_index
        )
        adj_index = target_index - preceding_in_dest

        by_list: dict[int, list[tuple[int, list[ActionItem]]]] = {}
        for loc, _ in src_locs:
            by_list.setdefault(id(loc.items), []).append((loc.index, loc.items))
        for entries in by_list.values():
            entries.sort(key=lambda pair: pair[0], reverse=True)
            for idx, items_list in entries:
                items_list.pop(idx)

        adj_index = max(0, min(adj_index, len(dest_list)))
        for offset, act in enumerate(actions):
            dest_list.insert(adj_index + offset, act)

        after_snapshot = w._current_macro.to_dict()
        if w._undo_stack.push_if_changed(before_snapshot, after_snapshot):
            w._prop_edit_baseline = after_snapshot
            w.action_tree.rebuild_tree(select_id=[a.id for a in actions])
            w._update_window_title()

    def renew_action_ids(self, item: ActionItem) -> None:
        item.id = str(uuid.uuid4())
        for child in item.items:
            self._win._renew_action_ids(child)

    def on_request_copy_actions(self, actions: list[ActionItem]) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not actions:
            return
        w._action_clipboard = [mw_mod.copy.deepcopy(act.to_dict()) for act in actions]
        w.status_bar.showMessage(Strings.COPIED_N_STEPS.format(count=len(actions)))

    def on_request_cut_actions(self, actions: list[ActionItem]) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not actions:
            return
        w._action_clipboard = [mw_mod.copy.deepcopy(act.to_dict()) for act in actions]
        w._on_request_delete_actions(actions)
        w.status_bar.showMessage(Strings.CUT_N_STEPS.format(count=len(actions)))

    def on_request_paste_actions(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if not w._action_clipboard:
            return
        w._cancel_step_test()
        sec_name, parent, ins_idx = w.action_tree.get_current_insertion_target()
        if parent is not None and any(d.get("type") == "group" for d in w._action_clipboard):
            loc = w._current_macro.find_action_location(parent)
            if loc is not None:
                sec_name = loc.section
                parent = None
                ins_idx = loc.index + 1

        new_actions: list[ActionItem] = []
        for d in w._action_clipboard:
            act = ActionItem.from_dict(mw_mod.copy.deepcopy(d))
            w._renew_action_ids(act)
            new_actions.append(act)

        if not new_actions:
            return

        w._record_undo_state()
        target_list = parent.items if parent is not None else getattr(w._current_macro, sec_name)
        ins_idx = max(0, min(ins_idx, len(target_list)))
        for i, act in enumerate(new_actions):
            target_list.insert(ins_idx + i, act)

        pasted_ids = [act.id for act in new_actions]
        w.action_tree.rebuild_tree(select_id=pasted_ids)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(Strings.PASTED_N_STEPS.format(count=len(new_actions)))

    def on_request_delete_actions(self, actions: list[ActionItem]) -> None:
        w = self._win
        if not actions:
            return
        w._cancel_step_test()

        locations = []
        for act in actions:
            loc = w._current_macro.find_action_location(act)
            if loc is not None:
                locations.append(loc)

        if not locations:
            return

        w._record_undo_state()
        by_list_id: dict[int, list[tuple[int, list[ActionItem]]]] = {}
        for loc in locations:
            list_id = id(loc.items)
            by_list_id.setdefault(list_id, []).append((loc.index, loc.items))

        for items_list in by_list_id.values():
            items_list.sort(key=lambda pair: pair[0], reverse=True)
            for idx, target_list in items_list:
                if 0 <= idx < len(target_list):
                    target_list.pop(idx)

        last_loc = locations[-1]
        if last_loc.items:
            next_select_id = last_loc.items[min(last_loc.index, len(last_loc.items) - 1)].id
        elif last_loc.parent is not None:
            next_select_id = f"empty_group_{last_loc.parent.id}"
        else:
            next_select_id = f"empty_{last_loc.section}"

        w.action_tree.rebuild_tree(select_id=next_select_id)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(Strings.DELETED_N_STEPS.format(count=len(locations)))

    def on_request_delete_action(self, action: ActionItem) -> None:
        self._win._on_request_delete_actions([action])

    def on_request_duplicate_action(self, action: ActionItem) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        location = w._current_macro.find_action_location(action)
        if location is None:
            return
        w._record_undo_state()
        new_act = mw_mod.copy.deepcopy(action)
        w._renew_action_ids(new_act)
        location.items.insert(location.index + 1, new_act)
        w.action_tree.rebuild_tree(select_id=new_act.id)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(Strings.STATUS_DUPLICATED_STEP.format(type=action.type))

    def on_move_up_clicked(self) -> None:
        w = self._win
        selected_act = w.action_tree._get_selected_action()
        if selected_act:
            w._on_request_move_up(selected_act)

    def on_move_down_clicked(self) -> None:
        w = self._win
        selected_act = w.action_tree._get_selected_action()
        if selected_act:
            w._on_request_move_down(selected_act)

    def on_request_move_up(self, action: ActionItem) -> None:
        self._win._move_action(action, -1)

    def on_request_move_down(self, action: ActionItem) -> None:
        self._win._move_action(action, 1)

    def move_action(self, action: ActionItem, offset: int) -> None:
        w = self._win
        location = w._current_macro.find_action_location(action)
        if location is None:
            return
        items, index = location.items, location.index
        target = index + offset
        if not 0 <= target < len(items):
            w.status_bar.showMessage(
                Strings.MOVE_BOUNDARY_TOP if offset < 0 else Strings.MOVE_BOUNDARY_BOTTOM
            )
            return
        w._record_undo_state()
        items[index], items[target] = items[target], items[index]
        w.action_tree.rebuild_tree(select_id=action.id)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(
            Strings.STATUS_MOVED_UP if offset < 0 else Strings.STATUS_MOVED_DOWN
        )

    def on_delete_action(self) -> None:
        w = self._win
        acts = w.action_tree._get_selected_actions()
        if len(acts) > 1:
            w._on_request_delete_actions(acts)
        elif len(acts) == 1:
            w._on_request_delete_action(acts[0])

    def on_request_toggle_enabled(self, actions: list[ActionItem]) -> None:
        w = self._win
        if w._is_running or not actions:
            return
        w._record_undo_state()
        target_enabled = not all(act.enabled for act in actions)
        toggled_ids = {act.id for act in actions}
        for act in actions:
            act.enabled = target_enabled
        w.action_tree.rebuild_tree()
        active_prop = w.prop_panel._current_action
        if active_prop is not None and active_prop.id in toggled_ids:
            w.prop_panel.set_action(active_prop)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(
            Strings.STATUS_TOGGLED_ENABLED.format(count=len(actions)), 3000
        )

    def insert_variable_into_current_action(self, col_name: str) -> None:
        w = self._win
        act = w.prop_panel._current_action
        if act is None or act.type != "type_text":
            w.status_bar.showMessage(Strings.SELECT_TYPE_TEXT_FIRST, 3000)
            return
        if col_name.startswith("{") and col_name.endswith("}"):
            col_name = col_name[1:-1]
        w.prop_panel._insert_column_token(col_name)

    # --- Visual Overlays, Selector Inspection, & Step Tests -------------------

    def locate_target_only(self, action: ActionItem) -> None:
        w = self._win
        w.status_bar.showMessage(Strings.LOCATE_TARGET_ACTIVE, 2000)
        target_mode = getattr(action, "target_mode", "coords")
        if target_mode == "selector" and getattr(action, "selector", None):
            w._validate_and_highlight_selector(action)
        elif getattr(action, "x", None) is not None and getattr(action, "y", None) is not None:
            w._show_screen_crosshair(action.x, action.y)
        elif getattr(action, "image", None):
            w._test_image_match(action)
        else:
            w.status_bar.showMessage(Strings.SELECTOR_SUMMARY_EMPTY, 2500)

    def show_screen_crosshair(self, x: int, y: int) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._crosshair_overlay = mw_mod.ScreenCrosshairOverlay(x, y)
        w.status_bar.showMessage(Strings.STATUS_SHOW_CROSSHAIR.format(x=x, y=y))

    def request_step_test(self, action: ActionItem) -> None:
        w = self._win
        if w._is_running:
            return
        if w._step_test_pending:
            w.status_bar.showMessage(Strings.STEP_TEST_BUSY, 2000)
            return
        seconds = int(float(w._user_settings.get("countdown_seconds", 3) or 0))
        if seconds <= 0:
            w._test_single_action(action)
            return
        w._step_test_pending = True
        w._step_test_action = action
        w._step_test_remaining = seconds
        w.status_bar.showMessage(Strings.STEP_TEST_COUNTDOWN.format(seconds=seconds))
        w._step_test_timer.start()

    def on_step_test_tick(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if (
            mw_mod.QApplication.activeModalWidget() is not None
            or mw_mod.QApplication.activePopupWidget() is not None
        ):
            w._cancel_step_test()
            w.status_bar.showMessage(Strings.STEP_TEST_CANCELLED_DIALOG, 3000)
            return
        w._step_test_remaining -= 1
        if w._step_test_remaining > 0:
            w.status_bar.showMessage(
                Strings.STEP_TEST_COUNTDOWN.format(seconds=w._step_test_remaining)
            )
            return
        action = w._step_test_action
        w._cancel_step_test()
        if action is None:
            return
        if w._current_macro.find_action_location(action) is None:
            w.status_bar.showMessage(Strings.STEP_TEST_CANCELLED, 3000)
            return
        w._test_single_action(action)

    def cancel_step_test(self) -> None:
        w = self._win
        w._step_test_timer.stop()
        w._step_test_pending = False
        w._step_test_action = None
        w._step_test_remaining = 0

    def test_single_action(self, action: ActionItem) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        if w._is_running:
            return
        try:
            from stepwise.engine.actions import execute_action

            sample_row = w._data_rows[0] if w._data_rows else {}
            pkg_dir = w._package_dir
            settings = getattr(w._current_macro, "settings", None) or {}
            def_wait = (
                float(getattr(settings, "default_wait_before", 0.2))
                if hasattr(settings, "default_wait_before")
                else 0.2
            )
            def_conf = (
                float(getattr(settings, "image_confidence", 0.95))
                if hasattr(settings, "image_confidence")
                else 0.95
            )
            def_poll = (
                float(getattr(settings, "poll_interval", 0.25))
                if hasattr(settings, "poll_interval")
                else 0.25
            )
            w.status_bar.showMessage(Strings.STATUS_TESTING_STEP.format(type=action.type))
            execute_action(
                action,
                sample_row,
                package_dir=pkg_dir,
                default_confidence=def_conf,
                default_wait_before=def_wait,
                poll_interval=def_poll,
            )
            w.status_bar.showMessage(Strings.STATUS_TEST_STEP_OK.format(type=action.type))
        except Exception as e:
            mw_mod.QMessageBox.warning(
                w, Strings.STEP_TEST_FAIL_TITLE, Strings.STEP_TEST_FAIL_MSG.format(error=e)
            )

    def test_image_match(self, action: ActionItem) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._cancel_step_test()
        if not action.image:
            mw_mod.QMessageBox.warning(w, Strings.MATCH_TEST_TITLE, Strings.MATCH_TEST_NO_IMAGE)
            return

        pkg_dir = w._package_dir
        target_path = (
            os.path.join(pkg_dir, action.image)
            if pkg_dir and not os.path.isabs(action.image)
            else action.image
        )

        if not os.path.exists(target_path):
            mw_mod.QMessageBox.warning(
                w,
                Strings.MATCH_TEST_TITLE,
                Strings.MATCH_TEST_NOT_FOUND.format(path=target_path),
            )
            return

        try:
            from stepwise.services.matcher import find_image_on_screen

            match_res = find_image_on_screen(
                target_path,
                confidence=action.confidence or 0.8,
                region=action.region,
                all_monitors=(action.type == "wait_image_gone"),
            )
            if match_res and match_res.found:
                w.status_bar.showMessage(
                    Strings.MATCH_TEST_FOUND_STATUS.format(
                        x=match_res.center_x,
                        y=match_res.center_y,
                        conf=match_res.confidence,
                    )
                )
                w._show_screen_crosshair(match_res.center_x, match_res.center_y)
            else:
                w.status_bar.showMessage(Strings.MATCH_TEST_FAIL_STATUS)
                mw_mod.QMessageBox.information(
                    w, Strings.MATCH_TEST_TITLE, Strings.MATCH_TEST_FAILED_MSG
                )
        except Exception as e:
            mw_mod.QMessageBox.warning(
                w, Strings.MATCH_TEST_TITLE, Strings.MATCH_TEST_ERROR_MSG.format(error=e)
            )

    def trigger_pick_overlay(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        act = w.prop_panel._current_action
        if not act:
            return

        def _on_picked(x: int, y: int) -> None:
            w._record_undo_state()
            act.x = x
            act.y = y
            w.prop_panel.set_action(act)
            w.action_tree.rebuild_tree()
            w._sync_property_undo_baseline()
            w._update_window_title()
            w.status_bar.showMessage(Strings.STATUS_PICKED_COORDS.format(x=x, y=y))

        w.overlay = mw_mod.CaptureOverlay(
            mode="pick", images_dir=os.path.join(w._package_dir, "images")
        )
        w.overlay.coords_picked.connect(_on_picked)
        w.overlay.show()

    def trigger_element_pick_overlay(self) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        act = w.prop_panel._current_action
        if not act or act.type != "click":
            return

        def _on_element_picked(selector: dict[str, Any], x: int, y: int) -> None:
            w._record_undo_state()
            act.target_mode = "selector"
            act.selector = selector
            act.x = x
            act.y = y
            w.prop_panel.set_action(act)
            w.action_tree.rebuild_tree()
            w._sync_property_undo_baseline()
            w._update_window_title()
            ctrl = selector.get("control_type") or "Element"
            name = selector.get("name") or selector.get("automation_id") or ""
            w.status_bar.showMessage(
                Strings.STATUS_PICKED_ELEMENT.format(ctrl=ctrl, name=name, x=x, y=y)
            )

        w.overlay = mw_mod.CaptureOverlay(
            mode="element", images_dir=os.path.join(w._package_dir, "images")
        )
        w.overlay.element_picked.connect(_on_element_picked)
        w.overlay.show()

    def validate_and_highlight_selector(self, action: ActionItem) -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        w._cancel_step_test()
        if not action.selector:
            mw_mod.QMessageBox.information(
                w, Strings.SELECTOR_VAL_TITLE, Strings.SELECTOR_SUMMARY_EMPTY
            )
            return
        try:
            from stepwise.services.uia_win import resolve_selector

            sample_row = w._data_rows[0] if w._data_rows else {}
            match = resolve_selector(action.selector, row_data=sample_row)
            label = f"[{match.control_type}] {match.name or match.automation_id or match.class_name}"
            w._element_highlight_overlay = mw_mod.ElementHighlightOverlay(
                match.rect, label=label
            )
            tx, ty = match.target_point()
            w.status_bar.showMessage(
                Strings.STATUS_SELECTOR_MATCHED.format(x=tx, y=ty, label=label)
            )
        except Exception as e:
            w.status_bar.showMessage(Strings.STATUS_SELECTOR_FAILED.format(error=e))
            mw_mod.QMessageBox.warning(w, Strings.SELECTOR_VAL_TITLE, str(e))

    def trigger_capture_overlay(self) -> None:
        self._win._trigger_capture_overlay_for("action")

    def trigger_capture_overlay_for(self, target: str = "action") -> None:
        import stepwise.ui.main_window as mw_mod

        w = self._win
        act = w.prop_panel._current_action
        if not act:
            return

        def _on_captured(rel_img: str, region: list[int]) -> None:
            w._record_undo_state()
            if target == "guard":
                if act.guard is not None:
                    act.guard.image = rel_img
                    act.guard.region = region
                else:
                    act.guard = ImageCondition(image=rel_img, region=region)
            elif target == "verify":
                if act.verify is not None:
                    act.verify.image = rel_img
                    act.verify.region = region
                else:
                    act.verify = ImageCondition(image=rel_img, region=region)
            else:
                act.image = rel_img
                act.region = region
            w.prop_panel.set_action(act)
            w.action_tree.rebuild_tree()
            w._prop_edit_baseline = w._current_macro.to_dict()
            w._update_window_title()
            w.status_bar.showMessage(Strings.STATUS_CAPTURED_IMAGE.format(path=rel_img))

        region_padding = 40 if (target == "action" and act.type == "wait_image_gone") else 0
        w.overlay = mw_mod.CaptureOverlay(
            mode="region",
            images_dir=os.path.join(w._package_dir, "images"),
            region_padding=region_padding,
        )
        w.overlay.region_captured.connect(_on_captured)
        w.overlay.capture_failed.connect(
            lambda error: mw_mod.QMessageBox.warning(
                w, Strings.CAPTURE_ERROR_TITLE, Strings.CAPTURE_ERROR.format(error=error)
            )
        )
        w.overlay.show()

    # --- Window Alignment Dialog ----------------------------------------------

    def open_window_align_dialog(self) -> None:
        w = self._win
        if w._is_running:
            return
        w._cancel_step_test()
        from stepwise.ui.window_align_dialog import WindowAlignDialog

        initial_title = ""
        initial_x = 0
        initial_y = 0
        initial_w = 1280
        initial_h = 720
        initial_maximize = False

        for act in w._current_macro.setup:
            if act.type == "window_set_bounds" and act.window_title.strip():
                initial_title = act.window_title.strip()
                initial_x = act.window_x
                initial_y = act.window_y
                initial_w = act.window_width
                initial_h = act.window_height
                initial_maximize = act.window_maximize
                break

        dlg = WindowAlignDialog(
            parent=w,
            initial_title=initial_title,
            initial_x=initial_x,
            initial_y=initial_y,
            initial_w=initial_w,
            initial_h=initial_h,
            initial_maximize=initial_maximize,
        )
        try:
            dlg.alignment_applied.connect(w._on_window_alignment_applied)
            dlg.exec()
        finally:
            dlg.deleteLater()

    def on_window_alignment_applied(
        self,
        title: str,
        x: int,
        y: int,
        width: int,
        height: int,
        maximize: bool,
        inject_setup: bool,
    ) -> None:
        w = self._win
        if not inject_setup:
            w.status_bar.showMessage(
                Strings.ALIGN_DIALOG_SUCCESS.format(title=title, x=x, y=y, w=width, h=height),
                4000,
            )
            return

        w._record_undo_state()
        target_act: ActionItem | None = None
        for act in w._current_macro.setup:
            if act.type == "window_set_bounds":
                act_title = act.window_title.strip().lower()
                if not act_title or act_title == title.strip().lower():
                    target_act = act
                    break

        if target_act is not None:
            target_act.window_title = title
            target_act.window_x = x
            target_act.window_y = y
            target_act.window_width = width
            target_act.window_height = height
            target_act.window_maximize = maximize
        else:
            target_act = ActionItem(
                type="window_set_bounds",
                window_title=title,
                window_x=x,
                window_y=y,
                window_width=width,
                window_height=height,
                window_maximize=maximize,
                enabled=True,
            )
            w._current_macro.setup.insert(0, target_act)

        w.action_tree.rebuild_tree(select_id=target_act.id)
        w.prop_panel.set_action(target_act)
        w._sync_property_undo_baseline()
        w._update_window_title()
        w.status_bar.showMessage(Strings.ALIGN_DIALOG_SETUP_ADDED, 4000)
