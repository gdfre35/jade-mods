#!/usr/bin/env python3
"""Interface grafica (GTK3) para editar o bot-settings.json do jade-bot.

- Le e grava o mesmo arquivo que o bot usa.
- Valida os valores antes de salvar (faixas, atalho, caminhos).
- Mostra, em tempo quase real, o estado publicado pelo detector.

Nao inicia nem controla o bot: as alteracoes passam a valer quando o bot for
reiniciado. Rode com:  python3 jade_bot_ui.py
"""

import os
import sys
import time

try:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
except Exception as exc:  # pragma: no cover - depende do sistema
    sys.stderr.write(
        "GTK3/PyGObject indisponivel (%s).\n"
        "Instale 'python-gobject' e 'gtk3' do seu sistema para usar a interface.\n"
        % exc
    )
    raise SystemExit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_config as cfg  # noqa: E402

APP_NAME = "Jade Bot"

ITEM_GROUPS = [
    ("Remnants", [
        "Remnant",
        "Skeleton Remnant",
        "Infested Bear Remnant",
        "Infested Black Wolf Remnant",
        "Bat Remnant",
    ]),
    ("1 - Iron", [
        "Iron Helmet", "Iron Platelegs", "Iron Boots",
        "Iron Gloves", "Iron Sword", "Iron Shield",
    ]),
    ("2 - Steel", [
        "Steel Helmet", "Steel Platelegs", "Steel Boots",
        "Steel Gloves", "Steel Sword", "Steel Shield",
    ]),
    ("3 - Galvanic", [
        "Galvanic Helmet", "Galvanic Platelegs", "Galvanic Boots",
        "Galvanic Gloves", "Galvanic Sword", "Galvanic Shield",
    ]),
    ("4 - Exalted", [
        "Exalted Helmet", "Exalted Platelegs", "Exalted Boots",
        "Exalted Gloves", "Exalted Sword", "Exalted Shield",
    ]),
    ("5 - Aegis", [
        "Aegis Helmet", "Aegis Platelegs", "Aegis Boots",
        "Aegis Gloves", "Aegis Sword", "Aegis Shield",
    ]),
]

KNOWN_ITEMS = [item for _, items in ITEM_GROUPS for item in items]


class SettingsWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="%s — Configurações" % APP_NAME)
        self.set_border_width(0)
        self.set_default_size(720, 760)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("destroy", Gtk.main_quit)

        self.path = cfg.settings_path()
        self.widgets = {}

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_propagate_natural_width(True)
        self.add(scroll)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_border_width(16)
        viewport = Gtk.Viewport()
        viewport.set_shadow_type(Gtk.ShadowType.NONE)
        viewport.add(outer)
        scroll.add(viewport)

        title = Gtk.Label()
        title.set_markup("<b><big>%s</big></b>" % APP_NAME)
        title.set_xalign(0)
        outer.pack_start(title, False, False, 0)

        path_label = Gtk.Label(label=self.path)
        path_label.set_xalign(0)
        path_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        path_label.get_style_context().add_class("dim-label")
        outer.pack_start(path_label, False, False, 0)

        outer.pack_start(self._build_behavior_frame(), False, False, 0)
        outer.pack_start(self._build_paths_frame(), False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        reload_btn = Gtk.Button(label="Recarregar")
        reload_btn.connect("clicked", self.on_reload)
        defaults_btn = Gtk.Button(label="Padrões")
        defaults_btn.connect("clicked", self.on_defaults)
        save_btn = Gtk.Button(label="Salvar")
        save_btn.get_style_context().add_class("suggested-action")
        save_btn.connect("clicked", self.on_save)
        actions.pack_start(reload_btn, False, False, 0)
        actions.pack_start(defaults_btn, False, False, 0)
        actions.pack_end(save_btn, False, False, 0)
        outer.pack_start(actions, False, False, 0)

        outer.pack_start(self._build_status_frame(), False, False, 0)

        self.status = Gtk.Label(label="Pronto.")
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        outer.pack_end(self.status, False, False, 0)

        self.on_reload()
        GLib.timeout_add(1000, self.refresh_status)

    # ------------------------------------------------------------------ UI
    def _row(self, grid, row, text, widget):
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_halign(Gtk.Align.START)
        grid.attach(label, 0, row, 1, 1)
        widget.set_hexpand(True)
        grid.attach(widget, 1, row, 1, 1)
        return widget

    def _build_behavior_frame(self):
        frame = Gtk.Frame()
        frame.set_label_widget(self._section_label("Comportamento"))
        grid = Gtk.Grid()
        grid.set_border_width(10)
        grid.set_row_spacing(8)
        grid.set_column_spacing(12)
        frame.add(grid)

        hotkey = Gtk.ComboBoxText()
        for key in cfg.HOTKEYS:
            hotkey.append_text(key)
        self.widgets["hotkey"] = self._row(grid, 0, "Atalho liga/desliga", hotkey)

        self.widgets["e_interval_s"] = self._row(
            grid, 1, "Intervalo da tecla E (s)",
            self._spin("e_interval_s"))
        self.widgets["q_hp_percent"] = self._row(
            grid, 2, "Usar Q com vida até (%)",
            self._spin("q_hp_percent"))
        self.widgets["q_cooldown_s"] = self._row(
            grid, 3, "Cooldown do Q (s)",
            self._spin("q_cooldown_s"))
        self.widgets["approach_range"] = self._row(
            grid, 4, "Distância p/ atacar",
            self._spin("approach_range"))
        self.widgets["calibrate_seconds"] = self._row(
            grid, 5, "Calibração WASD (s)",
            self._spin("calibrate_seconds"))

        reclick = Gtk.Switch()
        reclick.set_halign(Gtk.Align.START)
        self.widgets["reclick"] = self._row(grid, 6, "Reclicar no alvo", reclick)

        sweep = Gtk.Switch()
        sweep.set_halign(Gtk.Align.START)
        self.widgets["sweep"] = self._row(grid, 7, "Varrer a mira ao atacar", sweep)

        self.widgets["farm_radius"] = self._row(
            grid, 8, "Raio de atuação (m, 0=sem limite)",
            self._spin("farm_radius"))

        attack = Gtk.ComboBoxText()
        attack.append("right", "Clique direito")
        attack.append("left", "Clique esquerdo")
        attack.set_halign(Gtk.Align.START)
        attack.set_hexpand(True)
        self.widgets["attack_button"] = self._row(
            grid, 9, "Botão de ataque", attack)

        collect = Gtk.Switch()
        collect.set_halign(Gtk.Align.START)
        self.widgets["collect"] = self._row(
            grid, 10, "Coletar itens dropados", collect)

        items_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.collect_checks = {}
        for group_name, items in ITEM_GROUPS:
            grp_lbl = Gtk.Label()
            grp_lbl.set_markup("<small><b>%s</b></small>" % group_name)
            grp_lbl.set_xalign(0)
            items_box.pack_start(grp_lbl, False, False, 0)
            flow = Gtk.FlowBox()
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_max_children_per_line(3)
            flow.set_homogeneous(False)
            for item in items:
                cb = Gtk.CheckButton(label=item)
                self.collect_checks[item] = cb
                flow.add(cb)
            items_box.pack_start(flow, False, False, 0)

        custom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        custom_lbl = Gtk.Label(label="Outros:")
        custom_lbl.set_xalign(0)
        self.collect_custom_entry = Gtk.Entry()
        self.collect_custom_entry.set_placeholder_text(
            "itens extras separados por vírgula; vazio = todos se nada marcado")
        self.collect_custom_entry.set_hexpand(True)
        custom_box.pack_start(custom_lbl, False, False, 0)
        custom_box.pack_start(self.collect_custom_entry, True, True, 0)
        items_box.pack_start(custom_box, False, False, 0)

        self.widgets["collect_items"] = self._row(
            grid, 11, "Itens para coletar", items_box)

        return_death = Gtk.Switch()
        return_death.set_halign(Gtk.Align.START)
        self.widgets["return_on_death"] = self._row(
            grid, 12, "Voltar ao ponto de ativação ao morrer", return_death)

        self.widgets["return_timeout_s"] = self._row(
            grid, 13, "Tempo máximo p/ voltar (s)",
            self._spin("return_timeout_s"))

        auto_focus = Gtk.Switch()
        auto_focus.set_halign(Gtk.Align.START)
        self.widgets["auto_focus"] = self._row(
            grid, 14, "Roubar foco do jogo (desligado = não atrapalha PC)", auto_focus)

        unstuck = Gtk.Switch()
        unstuck.set_halign(Gtk.Align.START)
        self.widgets["unstuck"] = self._row(
            grid, 15, "Destravar quando preso", unstuck)

        self.widgets["unstuck_seconds"] = self._row(
            grid, 16, "Tempo para detectar preso (s)",
            self._spin("unstuck_seconds"))

        launch = Gtk.ComboBoxText()
        launch.append("attach", "Anexar ao jogo aberto (Steam/Proton)")
        launch.append("wine", "Abrir com Wine nativo")
        launch.set_halign(Gtk.Align.START)
        launch.set_hexpand(True)
        self.widgets["launch"] = self._row(grid, 17, "Iniciar o jogo", launch)

        return frame

    def _build_paths_frame(self):
        frame = Gtk.Frame()
        frame.set_label_widget(self._section_label("Caminhos"))
        grid = Gtk.Grid()
        grid.set_border_width(10)
        grid.set_row_spacing(8)
        grid.set_column_spacing(8)
        frame.add(grid)

        state_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        state_entry = Gtk.Entry()
        state_entry.set_placeholder_text("vazio = padrão (~/.jade-bot/bot_state.txt)")
        state_entry.set_hexpand(True)
        state_btn = Gtk.Button(label="…")
        state_btn.set_tooltip_text("Escolher o arquivo de estado")
        state_btn.connect("clicked", self.on_pick_state)
        state_box.pack_start(state_entry, True, True, 0)
        state_box.pack_start(state_btn, False, False, 0)
        self._row(grid, 0, "Arquivo de estado", state_box)
        self.widgets["state_path"] = state_entry

        game_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        game_entry = Gtk.Entry()
        game_entry.set_placeholder_text("vazio = detecção automática")
        game_entry.set_hexpand(True)
        game_btn = Gtk.Button(label="Procurar…")
        game_btn.connect("clicked", self.on_pick_game)
        game_box.pack_start(game_entry, True, True, 0)
        game_box.pack_start(game_btn, False, False, 0)
        self._row(grid, 1, "Executável do jogo", game_box)
        self.widgets["game_exe"] = game_entry

        return frame

    def _build_status_frame(self):
        frame = Gtk.Frame()
        frame.set_label_widget(self._section_label("Estado do detector"))
        grid = Gtk.Grid()
        grid.set_border_width(10)
        grid.set_row_spacing(4)
        grid.set_column_spacing(12)
        frame.add(grid)

        self.state_labels = {}
        for row, (key, text) in enumerate((
                ("conn", "Detector"),
                ("hp", "Vida"),
                ("mobs", "Mobs ao redor"),
                ("xp", "XP"),
                ("file", "Arquivo lido"))):
            label = Gtk.Label(label=text)
            label.set_xalign(0)
            value = Gtk.Label(label="—")
            value.set_xalign(0)
            value.set_selectable(True)
            grid.attach(label, 0, row, 1, 1)
            grid.attach(value, 1, row, 1, 1)
            self.state_labels[key] = value
        return frame

    def _section_label(self, text):
        label = Gtk.Label()
        label.set_markup("<b>%s</b>" % text)
        return label

    def _spin(self, key):
        low, high, step, digits = cfg.NUMERIC[key]
        spin = Gtk.SpinButton.new_with_range(low, high, step)
        spin.set_digits(digits)
        spin.set_numeric(True)
        spin.set_halign(Gtk.Align.START)
        return spin

    # ------------------------------------------------------------- dados
    def get_values(self):
        values = {}
        combo = self.widgets["hotkey"]
        values["hotkey"] = combo.get_active_text() or cfg.DEFAULTS["hotkey"]
        for key in cfg.NUMERIC:
            values[key] = self.widgets[key].get_value()
        for key in cfg.BOOL_KEYS:
            values[key] = bool(self.widgets[key].get_active())
        values["state_path"] = self.widgets["state_path"].get_text().strip()
        values["game_exe"] = self.widgets["game_exe"].get_text().strip()
        selected = [name for name, cb in self.collect_checks.items()
                    if cb.get_active()]
        custom = self.collect_custom_entry.get_text().strip()
        if custom:
            selected.extend([p.strip() for p in custom.split(",") if p.strip()])
        # Remove duplicatas preservando ordem
        seen = set()
        dedup = []
        for item in selected:
            key = item.lower()
            if key not in seen:
                seen.add(key)
                dedup.append(item)
        values["collect_items"] = ", ".join(dedup)
        values["attack_button"] = \
            self.widgets["attack_button"].get_active_id() or "right"
        values["launch"] = self.widgets["launch"].get_active_id() or "attach"
        return values

    def set_values(self, data):
        data = dict(cfg.DEFAULTS, **{k: v for k, v in data.items() if k in cfg.DEFAULTS})
        hotkey = str(data.get("hotkey", cfg.DEFAULTS["hotkey"])).upper()
        combo = self.widgets["hotkey"]
        model = combo.get_model()
        found = False
        for i, row in enumerate(model):
            if (row[0] or "").upper() == hotkey:
                combo.set_active(i)
                found = True
                break
        if not found:
            combo.append_text(hotkey)
            combo.set_active(len(model) - 1)
        for key in cfg.NUMERIC:
            try:
                self.widgets[key].set_value(float(data[key]))
            except (TypeError, ValueError):
                self.widgets[key].set_value(float(cfg.DEFAULTS[key]))
        for key in cfg.BOOL_KEYS:
            self.widgets[key].set_active(bool(data[key]))
        self.widgets["state_path"].set_text(str(data.get("state_path") or ""))
        self.widgets["game_exe"].set_text(str(data.get("game_exe") or ""))
        raw_items = str(data.get("collect_items") or "")
        parts = [p.strip() for p in raw_items.split(",") if p.strip()]
        known_lower = {k.lower(): k for k in KNOWN_ITEMS}
        for cb in self.collect_checks.values():
            cb.set_active(False)
        custom = []
        for part in parts:
            key = part.lower()
            if key in known_lower:
                self.collect_checks[known_lower[key]].set_active(True)
            else:
                # também marca se corresponde por substring? não, mantém custom
                custom.append(part)
        self.collect_custom_entry.set_text(", ".join(custom))
        attack = str(data.get("attack_button") or "right").lower()
        if not self.widgets["attack_button"].set_active_id(attack):
            self.widgets["attack_button"].set_active_id("right")
        launch = str(data.get("launch") or "attach").lower()
        if not self.widgets["launch"].set_active_id(launch):
            self.widgets["launch"].set_active_id("attach")

    def effective_state_path(self):
        return self.widgets["state_path"].get_text().strip() or cfg.default_state_path()

    def set_status(self, text):
        self.status.set_text(text)

    # ------------------------------------------------------------ acoes
    def on_save(self, *_):
        try:
            clean = cfg.save(self.path, self.get_values())
        except ValueError as exc:
            self.error("Configuração inválida", str(exc))
            return
        self.set_values(clean)
        self.set_status("Salvo em %s — reinicie o bot para aplicar." % self.path)

    def on_reload(self, *_):
        self.set_values(cfg.load(self.path))
        self.set_status("Configuração recarregada de %s" % self.path)

    def on_defaults(self, *_):
        self.set_values(cfg.DEFAULTS)
        self.set_status("Padrões carregados — clique em Salvar para gravar.")

    def on_pick_state(self, *_):
        dialog = Gtk.FileChooserDialog(
            title="Arquivo de estado do bot",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK, Gtk.ResponseType.OK)
        dialog.set_do_overwrite_confirmation(False)
        current = self.widgets["state_path"].get_text().strip()
        if current:
            dialog.set_filename(current)
        if dialog.run() == Gtk.ResponseType.OK:
            self.widgets["state_path"].set_text(dialog.get_filename() or "")
        dialog.destroy()

    def on_pick_game(self, *_):
        dialog = Gtk.FileChooserDialog(
            title="Executável do Project Jade MMO",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        filt = Gtk.FileFilter()
        filt.set_name("Executáveis")
        filt.add_pattern("*.exe")
        filt.add_pattern("*")
        dialog.add_filter(filt)
        current = self.widgets["game_exe"].get_text().strip()
        if current and os.path.exists(current):
            dialog.set_filename(current)
        if dialog.run() == Gtk.ResponseType.OK:
            self.widgets["game_exe"].set_text(dialog.get_filename() or "")
        dialog.destroy()

    def error(self, title, message):
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=title,
        )
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    # ------------------------------------------------------------ status
    def refresh_status(self):
        path = self.effective_state_path()
        self.state_labels["file"].set_text(path)
        state = cfg.read_state(path)
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            age = None

        if not state or state.get("ok") != 1.0 or age is None:
            self.state_labels["conn"].set_text("sem dados (jogo aberto com o detector?)")
            self.state_labels["hp"].set_text("—")
            self.state_labels["mobs"].set_text("—")
            self.state_labels["xp"].set_text("—")
            return True

        fresh = age <= 5.0
        self.state_labels["conn"].set_text(
            "%s (atualizado há %.1fs)" % ("ativo" if fresh else "parado", age))
        hp = state.get("hp", 0)
        maxhp = state.get("maxhp", 0) or 0
        self.state_labels["hp"].set_text(
            "%.0f / %.0f" % (hp, maxhp) if maxhp else "%.0f" % hp)
        self.state_labels["mobs"].set_text("%d" % int(state.get("mobs", 0) or 0))
        xp = state.get("xp2", state.get("xp", -1))
        self.state_labels["xp"].set_text("%.0f" % xp if xp is not None and xp >= 0 else "—")
        return True


def main():
    win = SettingsWindow()
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
