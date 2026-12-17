# -*- coding: utf-8 -*-
"""轻量动效：只动位置 / 透明度 / 颜色，200ms 内，不碰无边框窗口的 alpha。"""
import tkinter as tk

from .ui_theme import T, MOTION


def _mix(c1, c2, t):
    """两个 #RRGGBB 颜色按 t 插值"""
    try:
        a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        return '#%02X%02X%02X' % tuple(round(x + (y - x) * t) for x, y in zip(a, b))
    except Exception:
        return c2


class MotionMixin:
    # ---------- 页签滑动下划线 ----------
    def _slide_tab_ul(self, idx):
        bar = getattr(self, '_tab_ul', None)
        items = getattr(self, 'tab_items', None)
        if bar is None or not items or not (0 <= idx < len(items)):
            return
        try:
            item, lbl, _ = items[idx]
            x, w = item.winfo_x(), max(40, lbl.winfo_width())
        except Exception:
            return
        cur = getattr(self, '_tab_ul_geom', None)
        if cur is None:
            bar.place(x=x, y=41, width=w, height=3)
            self._tab_ul_geom = (x, w)
            return
        x0, w0 = cur
        steps = MOTION['steps']
        for i in range(1, steps + 1):
            t = i / steps
            e = 1 - (1 - t) ** 3          # ease-out
            xx, ww = round(x0 + (x - x0) * e), round(w0 + (w - w0) * e)
            self.after(i * MOTION['frame'],
                       lambda xx=xx, ww=ww: bar.place(x=xx, y=41, width=ww, height=3))
        self._tab_ul_geom = (x, w)

    # ---------- 面板轻微上移（只动位置，不动 alpha） ----------
    def _rise_window(self, win, top_y, distance=8):
        if win is None:
            return
        w = win.winfo_width()
        h = win.winfo_height()
        if w < 10 or h < 10:
            return
        steps = MOTION['steps']
        for i in range(steps + 1):
            t = i / steps
            e = 1 - (1 - t) ** 3
            y = round(top_y + distance * (1 - e))
            self.after(i * MOTION['frame'],
                       lambda y=y: win.geometry(f'{w}x{h}+{win.winfo_rootx()}+{y}')
                       if win.winfo_exists() else None)

    # ---------- toast 渐隐（渐变前景色，不改窗口透明度） ----------
    def _fade_label(self, lbl, text, color, hold=3200):
        if lbl is None:
            return
        seq = getattr(self, '_toast_seq', 0) + 1
        self._toast_seq = seq
        base = T['card']
        try:
            lbl.config(text=text, fg=color)
        except Exception:
            return
        fade_steps = MOTION['fade_steps']

        def clear():
            if seq != self._toast_seq or not lbl.winfo_exists():
                return
            for i in range(1, fade_steps + 1):
                self.after(i * MOTION['frame'],
                           lambda i=i: lbl.config(fg=_mix(color, base, i / fade_steps))
                           if lbl.winfo_exists() and seq == self._toast_seq else None)
            self.after((fade_steps + 1) * MOTION['frame'],
                       lambda: lbl.config(text='') if lbl.winfo_exists()
                       and seq == self._toast_seq else None)

        self.after(hold, clear)

    # ---------- 列表逐行淡入（背景由浅到白） ----------
    def _reveal_row(self, widget, delay=0):
        if widget is None:
            return
        steps = MOTION['fade_steps']

        def tick(i=0):
            if not widget.winfo_exists():
                return
            if i == 0:
                try:
                    widget.config(bg=_mix(T['card'], T['hover'], 1))
                except Exception:
                    return
            if i < steps:
                widget.after(MOTION['frame'], lambda: tick(i + 1))
            else:
                try:
                    widget.config(bg=T['card'])
                except Exception:
                    pass

        widget.after(delay, tick)
