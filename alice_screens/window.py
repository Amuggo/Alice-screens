"""Окно на рабочем столе Linux (GTK + WebKitGTK): экран Алисы или «динамический остров».

Запускается сервером как отдельный процесс: python -m alice_screens.window --url http://127.0.0.1:8080/
Fedora: sudo dnf install python3-gobject gtk3 webkit2gtk4.1
"""
from __future__ import annotations

import argparse
import os
import sys
from urllib.parse import urlsplit

EXIT_NO_GTK = 3  # нет GTK/WebKit: сервер откроет страницу в браузере

ISLAND_W, ISLAND_H = 420, 110


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="alice_screens.window")
    p.add_argument("--url", required=True)
    p.add_argument("--title", default="Alice Screens")
    p.add_argument("--fullscreen", action="store_true")
    p.add_argument("--island", action="store_true", help="прозрачное окно поверх всех, клики проходят насквозь")
    p.add_argument("--widget", action="store_true", help="окно-виджет: без рамки, не в панели задач, на всех рабочих столах")
    p.add_argument("--on-top", action="store_true", help="виджет поверх остальных окон (по умолчанию под ними)")
    p.add_argument("--size", default="", help="размер окна WxH (по умолчанию 1280x720, для виджета 480x300)")
    p.add_argument("--pos", default="", help="положение виджета X,Y на главном мониторе (по умолчанию правый нижний угол)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    # Остров должен быть поверх всех окон и сверху по центру. Под Wayland GNOME этого не позволяет,
    # поэтому показываем его через XWayland (GDK_BACKEND=x11), если он есть.
    if (args.island or args.widget) and os.environ.get("WAYLAND_DISPLAY") and os.environ.get("DISPLAY"):
        os.environ.setdefault("GDK_BACKEND", "x11")
    # под Wayland остров и виджет принудительно идут через XWayland (см. ниже), а там
    # DMABUF-рендер WebKit падает с «Failed to create gbm buffer» и окно остаётся пустым.
    # Отключаем DMABUF для них и для обычного окна, если его тоже запустили через X11/XWayland;
    # native Wayland-окно оставляем с DMABUF — так отрисовка плавнее.
    x11_on_wayland = bool(os.environ.get("WAYLAND_DISPLAY")) and "x11" in os.environ.get("GDK_BACKEND", "").split(",")
    if args.island or args.widget or x11_on_wayland:
        os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")  # без этого подтягивается Gdk 4.0 и конфликтует с Gtk 3
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import Gdk, Gtk, WebKit2
    except (ImportError, ValueError) as e:
        print(f"Нет GTK/WebKit ({e}).\nFedora: sudo dnf install python3-gobject gtk3 webkit2gtk4.1", file=sys.stderr)
        return EXIT_NO_GTK

    win = Gtk.Window(title=args.title)
    # Разрешаем автозапуск звука и Web Audio без клика мышью. Одного
    # media_playback_requires_user_gesture=False в WebKitGTK 2.5x мало: без WebsitePolicies
    # со значением autoplay=ALLOW браузер отклоняет audio.play() (NotAllowedError) и держит
    # AudioContext в suspended, поэтому спектрограмма появлялась только после первого клика.
    try:
        policies = WebKit2.WebsitePolicies(autoplay=WebKit2.AutoplayPolicy.ALLOW)
        view = WebKit2.WebView(website_policies=policies)
    except (AttributeError, TypeError):
        view = WebKit2.WebView()  # старый WebKit без WebsitePolicies
    settings = view.get_settings()
    settings.set_enable_developer_extras(False)
    settings.set_media_playback_requires_user_gesture(False)
    # никаких модальных окон и свайпов «назад/вперёд»: страница — это плеер, а не браузер
    for setter, value in (("set_allow_modal_dialogs", False),
                          ("set_enable_back_forward_navigation_gestures", False)):
        try:
            getattr(settings, setter)(value)
        except (AttributeError, TypeError):
            pass
    try:
        win.set_icon_name("multimedia-player")
    except Exception:
        pass
    if not args.island:
        # тёмный фон до загрузки страницы: без белой вспышки при открытии окна
        view.set_background_color(Gdk.RGBA(0x17 / 255, 0x14 / 255, 0x1c / 255, 1))
        # заголовок окна повторяет название трека (его выставляет страница);
        # служебные заголовки страницы («Алиса») не мелькают в заголовке окна до прихода данных
        def on_title(*_):
            title = (view.get_title() or "").strip()
            win.set_title(args.title if title in ("", "Алиса", "Остров") else title)

        view.connect("notify::title", on_title)
        # в окне плеера не нужно браузерное меню по правой кнопке
        view.connect("context-menu", lambda *_: True)

        # уводить окно с плеера на чужой адрес (перетащили ссылку/файл, кликнули) нельзя
        origin = "{0.scheme}://{0.netloc}".format(urlsplit(args.url))

        def same_origin(uri: str) -> bool:
            try:
                return "{0.scheme}://{0.netloc}".format(urlsplit(uri)) == origin
            except ValueError:
                return False

        def on_decide(_view, decision, decision_type):
            try:
                if decision_type == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                    uri = decision.get_navigation_action().get_request().get_uri() or ""
                    if not same_origin(uri):
                        decision.ignore()
                        return True
            except Exception:
                pass
            return False

        view.connect("decide-policy", on_decide)
    view.load_uri(args.url)
    win.add(view)
    win.connect("destroy", Gtk.main_quit)

    if args.island:
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_accept_focus(False)
        win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        win.set_default_size(ISLAND_W, ISLAND_H)
        win.set_app_paintable(True)
        visual = win.get_screen().get_rgba_visual()
        if visual:
            win.set_visual(visual)
        view.set_background_color(Gdk.RGBA(0, 0, 0, 0))

        def place(*_):
            display = Gdk.Display.get_default()
            mon = display.get_primary_monitor() or display.get_monitor(0)
            geo = mon.get_geometry()
            win.move(geo.x + (geo.width - ISLAND_W) // 2, geo.y)

        def click_through(widget):
            try:  # пустая область ввода: мышь и клавиатура проходят сквозь окно
                import cairo
                widget.get_window().input_shape_combine_region(cairo.Region(), 0, 0)
            except Exception:
                pass

        win.connect("realize", click_through)
        win.connect("map", place)
    elif args.widget:
        try:
            w, h = (int(x) for x in (args.size or "480x300").lower().split("x"))
        except ValueError:
            w, h = 480, 300
        win.set_decorated(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        win.set_default_size(w, h)
        win.stick()  # на всех рабочих столах
        (win.set_keep_above if args.on_top else win.set_keep_below)(True)

        def place_widget(*_):
            display = Gdk.Display.get_default()
            mon = display.get_primary_monitor() or display.get_monitor(0)
            geo = mon.get_geometry()
            try:
                x, y = (int(v) for v in args.pos.split(","))
            except ValueError:
                x, y = geo.width - w - 24, geo.height - h - 48  # правый нижний угол
            win.move(geo.x + x, geo.y + y)

        def on_press(_w, ev):  # Alt + перетаскивание левой кнопкой двигает виджет
            if ev.button == 1 and ev.state & Gdk.ModifierType.MOD1_MASK:
                win.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
                return True
            return False

        def on_key_widget(_w, ev):  # Ctrl+Q закрывает виджет
            state = ev.state & Gtk.accelerator_get_default_mod_mask()
            if ev.keyval == Gdk.KEY_q and state & Gdk.ModifierType.CONTROL_MASK:
                Gtk.main_quit()
                return True
            return False

        view.connect("button-press-event", on_press)
        win.connect("key-press-event", on_key_widget)
        view.connect("key-press-event", on_key_widget)
        place_widget()
        win.connect("map", place_widget)
    else:
        try:
            w, h = (int(x) for x in (args.size or "1280x720").lower().split("x"))
        except ValueError:
            w, h = 1280, 720
        win.set_default_size(w, h)
        win.set_position(Gtk.WindowPosition.CENTER)

        def on_key(_w, ev):  # Ctrl+Q — закрыть окно, F11 — полный экран, Esc — выйти из него
            state = ev.state & Gtk.accelerator_get_default_mod_mask()
            if ev.keyval == Gdk.KEY_q and state & Gdk.ModifierType.CONTROL_MASK:
                Gtk.main_quit()
                return True
            fullscreen = bool(win.get_window().get_state() & Gdk.WindowState.FULLSCREEN)
            if ev.keyval == Gdk.KEY_F11:
                (win.unfullscreen if fullscreen else win.fullscreen)()
                return True
            if ev.keyval == Gdk.KEY_Escape and fullscreen:
                win.unfullscreen()
                return True
            return False

        win.connect("key-press-event", on_key)
        # клавиши приходят в WebView, когда фокус на странице (а он там почти всегда) —
        # ловим их и на WebView, возвращая False для всего, что нужно странице (пробел, стрелки, V/L/I)
        view.connect("key-press-event", on_key)

    win.show_all()
    if not args.island and not args.widget:
        # фокус на странице, чтобы сразу работали пробел, стрелки и остальные горячие клавиши
        view.grab_focus()
        if args.fullscreen:
            win.fullscreen()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
