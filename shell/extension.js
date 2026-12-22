import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

// Only opens the interactive shell UI. Never expose image data over D-Bus.
const iface = '<node><interface name="org.gnome.Shell.Extensions.LumaPin"><method name="Open"/></interface></node>';
export default class LumaPin extends Extension {
    enable() {
        this.ui = Main.screenshotUI;
        this.active = false;
        this.busy = false;
        this.row = new St.BoxLayout({
            visible: false, x_align: Clutter.ActorAlign.CENTER,
            style: 'spacing: 12px; margin-top: 8px;',
        });
        for (const [name, action] of [['贴图', 'pin'], ['标注', 'edit'], ['识别文字', 'ocr'], ['扫码', 'qr']]) {
            const button = new St.Button({
                label: name, style_class: 'button', can_focus: true,
                style: 'padding: 7px 18px; border-radius: 12px;',
            });
            button.connect('clicked', () => this.capture(action).catch(logError));
            this.row.add_child(button);
        }
        this.ui._panel.add_child(this.row);
        this.closed = this.ui.connect('closed', () => {
            this.active = false;
            this.row.hide();
        });
        this.toggle = this.ui._shotButton.connect('notify::checked', () => {
            this.row.visible = this.active && this.ui._shotButton.checked;
        });
        this.api = Gio.DBusExportedObject.wrapJSObject(iface, this);
        this.api.export(Gio.DBus.session, '/org/gnome/Shell/Extensions/LumaPin');
    }

    Open() {
        if (Main.sessionMode.isLocked || this.ui.visible || this.ui.screencast_in_progress ||
            this.ui._openingCoroutineInProgress || this.active)
            return;
        this.active = true;
        this.row.show();
        // GNOME 50 UIMode.SCREENSHOT_ONLY
        this.ui.open(2).catch(logError).finally(() => {
            if (this.ui && this.active && this.ui.visible)
                this.ui._castButton.hide();
            if (this.ui && !this.ui.visible) {
                this.active = false;
                this.row.hide();
            }
        });
    }

    async capture(action) {
        const ui = this.ui;
        if (!this.active || this.busy || !ui._shotButton.checked)
            return;
        let scale = ui._scale;
        let content = ui._stageScreenshot.get_content();
        let pointer = ui._cursor.content?.get_texture();
        let {x, y} = ui._cursor;
        let rect;
        if (ui._windowButton.checked) {
            const win = ui._windowSelectors.flatMap(s => s.windows()).find(w => w.checked);
            if (!win)
                return;
            content = win.windowContent;
            scale = win.bufferScale;
            pointer = win.getCursorTexture()?.get_texture();
            ({x, y} = win.cursorPoint);
            rect = [0, 0, -1, -1];
        } else {
            rect = ui._getSelectedGeometry(true);
        }
        if (!content)
            return;
        this.busy = true;
        try {
            const stream = Gio.MemoryOutputStream.new_resizable();
            await Shell.Screenshot.composite_to_stream(
                content.get_texture(), ...rect, scale,
                ui._cursor.visible ? pointer ?? null : null,
                x * scale, y * scale, ui._cursorScale, stream);
            stream.close(null);
            if (!this.active || !ui.visible)
                return;
            const path = GLib.build_filenamev([GLib.get_home_dir(), 'LumaPin', 'lumapin.py']);
            const proc = Gio.Subprocess.new(['/usr/bin/python3', path, 'native-'+action],
                Gio.SubprocessFlags.STDIN_PIPE);
            proc.communicate_async(stream.steal_as_bytes(), null, (p, res) => {
                try { p.communicate_finish(res); } catch (e) { logError(e); }
            });
            ui.close();
        } catch (error) {
            Main.notifyError('LumaPin', error.message);
        } finally {
            this.busy = false;
        }
    }

    disable() {
        this.active = false;
        this.ui._syncCastButton();
        this.api.unexport();
        this.ui.disconnect(this.closed);
        this.ui._shotButton.disconnect(this.toggle);
        this.row.destroy();
        this.ui = null;
    }
}
