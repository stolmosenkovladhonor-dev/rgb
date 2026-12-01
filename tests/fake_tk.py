"""Заглушка tkinter: позволяет прогнать код интерфейса без дисплея (ловит NameError, неверные атрибуты, логические ошибки)."""
import sys
import types


class Misc:
    def __init__(self, master=None, *a, **k):
        self.master = master if isinstance(master, Misc) else None
        self.opts = dict(k)
        self.children = []
        self.bindings = {}
        if self.master is not None:
            self.master.children.append(self)
        self.visible = True

    def configure(self, **k):
        self.opts.update(k)

    config = configure

    def cget(self, k):
        return self.opts.get(k)

    def __getitem__(self, k):
        return self.opts[k]

    def pack(self, **k): self.visible = True
    def grid(self, **k): self.visible = True
    def place(self, **k): pass
    def pack_forget(self): self.visible = False
    def pack_propagate(self, *a): pass
    def columnconfigure(self, *a, **k): pass
    def bind(self, seq, fn=None, add=None): self.bindings[seq] = fn
    def bind_all(self, *a, **k): pass
    def unbind_all(self, *a): pass
    def after(self, ms, fn=None, *a): return "after#1"
    def winfo_children(self): return list(self.children)
    def winfo_width(self): return 400
    def winfo_height(self): return 28
    def winfo_reqheight(self): return 1500
    def winfo_id(self): return 1
    def update_idletasks(self): pass
    def focus_set(self): pass

    def destroy(self):
        for c in list(self.children):
            c.destroy()
        if self.master is not None and self in self.master.children:
            self.master.children.remove(self)


class Canvas(Misc):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.items = 0

    def _item(self, *a, **k):
        self.items += 1
        return self.items

    create_line = create_oval = create_rectangle = create_arc = create_text = create_window = create_polygon = _item
    def delete(self, *a): self.items = 0
    def itemconfigure(self, *a, **k): pass
    def coords(self, *a): pass
    def bbox(self, *a): return (0, 0, 10, 10)
    def yview_scroll(self, *a): pass


class Tk(Misc):
    def title(self, *a): pass
    def geometry(self, *a): pass
    def minsize(self, *a): pass
    def protocol(self, *a): pass
    def iconbitmap(self, *a): pass
    def iconphoto(self, *a): pass
    def mainloop(self): pass
    def withdraw(self): pass


class Menu(Misc):
    def add_command(self, **k): pass
    def add_cascade(self, **k): pass
    def add_radiobutton(self, **k): pass
    def add_separator(self): pass
    def delete(self, *a): pass
    def tk_popup(self, *a): pass
    def grab_release(self): pass


class BooleanVar:
    def __init__(self, master=None, value=False): self.v = value
    def get(self): return self.v
    def set(self, v): self.v = v


class StringVar(BooleanVar):
    pass


class PhotoImage(Misc):
    pass


def install():
    tk = types.ModuleType("tkinter")
    for name in ("Frame", "Label", "Checkbutton", "Button", "Toplevel", "Scrollbar"):
        setattr(tk, name, type(name, (Misc,), {}))
    tk.Canvas, tk.Tk, tk.Menu, tk.BooleanVar, tk.StringVar, tk.PhotoImage = Canvas, Tk, Menu, BooleanVar, StringVar, PhotoImage
    cc = types.ModuleType("tkinter.colorchooser")
    cc.askcolor = lambda **k: ((10, 200, 30), "#0ac81e")
    sd = types.ModuleType("tkinter.simpledialog")
    sd.askstring = lambda *a, **k: "Новое имя"
    mb = types.ModuleType("tkinter.messagebox")
    mb.showerror = lambda *a, **k: None
    tk.colorchooser, tk.simpledialog, tk.messagebox = cc, sd, mb
    sys.modules.update({"tkinter": tk, "tkinter.colorchooser": cc, "tkinter.simpledialog": sd, "tkinter.messagebox": mb})
    return tk
