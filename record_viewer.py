"""Local-only Windows manager for Personal and Experience records."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import personal as repo


class Viewer:
    def __init__(self, w: tk.Tk):
        self.w = w
        w.title('AnchorRAG  ·  记忆与经验')
        w.geometry('1030x685')
        w.minsize(855, 575)
        w.configure(bg='#f3f6fa')
        w.option_add('*Font', '{Microsoft YaHei UI} 10')

        self.pool = ThreadPoolExecutor(max_workers=1)
        self.active = None
        self.busy = False
        self.data: dict = {}
        self.baseline = None
        self.previous = 'memory'

        self.kind = tk.StringVar(value='memory')
        self.query = tk.StringVar()
        self.title = tk.StringVar()
        self.project = tk.StringVar()
        self.category = tk.StringVar()
        self.tip = tk.StringVar()
        self.count = tk.StringVar()
        self.src = tk.StringVar()
        self.state = tk.StringVar()

        self._init_style()
        self._build_ui()
        w.protocol('WM_DELETE_WINDOW', self.close)
        self.reload()

    def _init_style(self) -> None:
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('.', background='#f3f6fa', foreground='#18334a', font=('Microsoft YaHei UI', 10))
        style.configure('TButton', padding=(10, 6), background='#e4ecf5', borderwidth=0)
        style.configure('Strong.TButton', background='#14695f', foreground='white')
        style.map('Strong.TButton', background=[('active', '#0e5e53')])
        style.configure('Treeview', rowheight=33, fieldbackground='white', background='white', borderwidth=0)
        style.map('Treeview', background=[('selected', '#d7eeeb')], foreground=[('selected', '#10473e')])
        style.configure('Treeview.Heading', padding=5)
        style.configure('TEntry', padding=6)
        style.configure('TCombobox', padding=5)

    def _build_ui(self) -> None:
        shell = ttk.Frame(self.w, padding=(22, 18))
        shell.pack(fill='both', expand=True)

        top = ttk.Frame(shell)
        top.pack(fill='x', pady=(0, 15))
        ttk.Label(top, text='记忆与经验', font=('Microsoft YaHei UI', 17, 'bold')).pack(side='left')
        ttk.Label(top, text='仅本机操作  ·  Windows 账户加密', foreground='#416d64').pack(side='right')

        body = ttk.Frame(shell)
        body.pack(fill='both', expand=True)

        side = ttk.Frame(body, width=360)
        side.pack(side='left', fill='y', padx=(0, 22))
        side.pack_propagate(False)

        row = ttk.Frame(side)
        row.pack(fill='x', pady=(0, 12))
        for key, txt in (('memory', '个人记忆'), ('experience', '项目经验')):
            ttk.Radiobutton(row, text=txt, value=key, variable=self.kind, command=self.switch).pack(side='left', padx=(0, 12))
        ttk.Button(row, text='刷新', command=self.refresh).pack(side='right')

        ttk.Label(side, text='搜索标题、项目、分类或正文').pack(anchor='w')
        ttk.Entry(side, textvariable=self.query).pack(fill='x', pady=(4, 10))

        self.tree = ttk.Treeview(side, columns=('title', 'project'), show='headings', selectmode='browse')
        for k, label, width in (('title', '标题', 210), ('project', '项目', 120)):
            self.tree.heading(k, text=label)
            self.tree.column(k, width=width, minwidth=70)
        scroll = ttk.Scrollbar(side, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        ttk.Label(side, textvariable=self.count).pack(side='bottom', anchor='w', pady=(10, 0))
        scroll.pack(side='right', fill='y')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.select)
        self.query.trace_add('write', lambda *_: self.display())

        panel = ttk.Frame(body)
        panel.pack(side='left', fill='both', expand=True)
        head = ttk.Frame(panel)
        head.pack(fill='x')
        ttk.Label(head, textvariable=self.state, font=('Microsoft YaHei UI', 12, 'bold')).pack(side='left')
        ttk.Button(head, text='＋ 新建', command=self.new).pack(side='right')

        ttk.Label(panel, text='标题').pack(anchor='w', pady=(10, 4))
        ttk.Entry(panel, textvariable=self.title).pack(fill='x')

        duo = ttk.Frame(panel)
        duo.pack(fill='x', pady=10)
        cat_box = ttk.Frame(duo)
        cat_box.pack(side='left', padx=(0, 14))
        ttk.Label(cat_box, text='分类').pack(anchor='w')
        self.box = ttk.Combobox(cat_box, textvariable=self.category, width=13)
        self.box.pack(fill='x', pady=(4, 0))
        ttk.Label(duo, text='所属项目（留空为通用）').pack(anchor='w')
        ttk.Entry(duo, textvariable=self.project).pack(fill='x', pady=(4, 0))

        ttk.Label(panel, text='正文　·　请勿填写密码、私钥或验证码').pack(anchor='w')
        self.body = ScrolledText(panel, wrap='char', height=8, font=('Microsoft YaHei UI', 11), padx=10, pady=8, relief='flat', undo=False)
        self.body.pack(fill='both', expand=True, pady=(4, 9))
        ttk.Label(panel, textvariable=self.src, foreground='#496179', wraplength=420).pack(anchor='w')

        actions = ttk.Frame(panel)
        actions.pack(fill='x', pady=(10, 0))
        ttk.Button(actions, text='删除此条', command=self.delete).pack(side='left')
        ttk.Button(actions, text='保存到本机', style='Strong.TButton', command=self.save).pack(side='right')
        ttk.Label(shell, textvariable=self.tip, foreground='#126358', wraplength=790).pack(anchor='w', pady=(14, 0))

    def values(self) -> dict:
        return {
            'title': self.title.get(),
            'project': self.project.get(),
            'category': self.category.get(),
            'body': self.body.get('1.0', 'end-1c'),
        }

    def discard(self) -> bool:
        return not self.busy and (
            self.values() == self.baseline
            or messagebox.askyesno('未保存的内容', '放弃当前未保存的修改？', default='no')
        )

    def switch(self) -> None:
        if self.kind.get() == self.previous:
            return
        if not self.discard():
            self.kind.set(self.previous)
            return
        self.previous = self.kind.get()
        self.query.set('')
        self.reload()

    def load(self, d=None) -> None:
        self.active = d
        d = d or {}
        self.title.set(d.get('title', ''))
        self.project.set(d.get('project', ''))
        cats = repo.KINDS[self.kind.get()][1]
        self.box['values'] = cats
        self.category.set(d.get('category', cats[0]))
        self.state.set('编辑记录' if d else '新建记录')
        self.src.set(f"{d['source']}  ·  版本 {d['version']}  ·  {d['modified'][:16]}" if d else '首次保存会在本地加载向量模型。')
        self.body.delete('1.0', 'end')
        self.body.insert('1.0', d.get('body', ''))
        self.baseline = self.values()

    def display(self) -> None:
        self.tree.delete(*self.tree.get_children())
        q = repo.scope(self.query.get())
        for d in self.data.values():
            if q in repo.scope(' '.join(d[k] for k in ('title', 'project', 'category', 'body'))):
                self.tree.insert('', 'end', iid=d['id'], values=(d['title'], d['project'] or '通用'))
        self.count.set(f'显示 {len(self.tree.get_children())} / {len(self.data)} 条')
        if self.active and self.tree.exists(self.active['id']):
            self.tree.selection_set(self.active['id'])

    def reload(self, pick=None) -> None:
        try:
            self.data = {d['id']: d for _, d in repo.entries(self.kind.get(), None, '')}
        except Exception as exc:
            self.data = {}
            messagebox.showerror('读取失败', str(exc))
        self.load(self.data.get(pick))
        self.display()
        self.tip.set('可直接新建记录。搜索仅在本机进行。' if not self.data else '按项目区分同名记录。')

    def refresh(self) -> None:
        if self.discard():
            self.reload()

    def new(self) -> None:
        if self.discard():
            self.load()
            self.display()

    def select(self, _event) -> None:
        ids = self.tree.selection()
        if not ids or (self.active and ids[0] == self.active['id']):
            return
        if not self.discard():
            if self.active and self.tree.exists(self.active['id']):
                self.tree.selection_set(self.active['id'])
            else:
                self.tree.selection_remove(*ids)
            return
        self.load(self.data[ids[0]])

    def save(self, keep: bool = False) -> None:
        if self.busy:
            return
        self.busy = True
        self.tip.set('正在本机创建索引并加密…')
        values = self.values()
        current = self.active
        if current:
            task = self.pool.submit(repo.memory_update, current['id'], current['version'], **values, keep_both=keep)
        else:
            task = self.pool.submit(repo.memory_save, self.kind.get(), **values, source='本机手动输入', keep_both=keep)

        def poll() -> None:
            if not task.done():
                self.w.after(100, poll)
                return
            self.busy = False
            try:
                res = task.result()
                if res['status'] == 'duplicate':
                    self.tip.set('内容已存在，未重复写入。已有记录：' + res['existing']['title'])
                    return
                if res['status'] == 'check_similar':
                    if messagebox.askyesno('发现相似记录', f"已有「{res['candidates'][0]['title']}」，仍然分别保留？", default='no'):
                        self.save(True)
                    else:
                        self.tip.set('已取消保存，原记录未修改。')
                    return
                changed = self.values() if self.values() != values else None
                self.query.set('')
                self.reload(res['record']['id'])
                if changed:
                    for name in ('title', 'category', 'project'):
                        getattr(self, name).set(changed[name])
                    self.body.delete('1.0', 'end')
                    self.body.insert('1.0', changed['body'])
                self.tip.set('先前版本已保存，后续输入还需再保存。' if changed else '已在本机保存。')
            except Exception as exc:
                self.tip.set(f'未保存。{exc}')

        poll()

    def delete(self) -> None:
        d = self.active
        if self.busy or not d:
            return
        if messagebox.askyesno('删除记录', f"删除「{d['title']}」及检索向量？本操作无法撤销。", default='no'):
            try:
                repo.memory_delete(d['id'], d['version'])
                self.reload()
                self.tip.set('已删除。')
            except Exception as exc:
                self.tip.set(str(exc))

    def close(self) -> None:
        if self.discard():
            self.pool.shutdown(wait=False)
            self.w.destroy()


if __name__ == '__main__':
    win = tk.Tk()
    Viewer(win)
    win.mainloop()
