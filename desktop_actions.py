"""Explicit desktop actions. The transport never resolves attributes from request data."""
from functools import partial


class Actions:
    def __init__(self):
        self._handlers = {}

    @property
    def names(self):
        return frozenset(self._handlers)

    def add(self, name, handler):
        if name in self._handlers:
            raise ValueError(f'重复操作 {name}')
        self._handlers[name] = handler

    def group(self, names, handler):
        for name in names:
            self.add(name, partial(handler, name))

    def dispatch(self, action, data):
        handler = self._handlers.get(action)
        if handler is None:
            raise ValueError('操作不存在')
        return handler(data)


def register_documents(routes, *, lock, import_lock, invalidate, recycle, inventory, mkdir,
                       catalog, source_path):
    """All document mutations retain lock ordering and invalidate snapshots on failure."""
    def material_note(d):
        import documents
        import material_notes
        if 'body' not in d:
            with lock, catalog.connection() as c:
                path = documents.selected([d['path']])[0]
                return material_notes.lookup(c, [catalog.rel(path)])
        with lock, documents.exclusive(), catalog.connection() as c:
            documents.recover_moves(c)
            path = documents.selected([d['path']])[0]
            return material_notes.save(c, path, d['body'], d.get('previous',''))

    routes.add('materialNote', material_note)

    def import_selection(action, d):
        import documents
        import file_import
        paste = action == 'pasteImport'
        if paste:
            paths, move = file_import.clipboard()
        else:
            paths, move = file_import.choose(d.get('folder') is True), True
        if not paths:
            return {'empty': True}
        with import_lock, documents.exclusive():
            try:
                result = file_import.import_paths(paths, d['target'], move, paste=paste)
                return {**result, 'move': move}
            finally:
                invalidate()

    routes.group(('chooseImport', 'pasteImport'), import_selection)

    def manage(d):
        import documents
        if d.get('op') == 'open':
            return documents.manage(d, recycle)
        with lock, import_lock, documents.exclusive():
            try:
                return documents.manage(d, recycle)
            finally:
                invalidate()

    routes.add('documents', manage)

    def classify(action, d):
        import documents
        with lock, documents.exclusive():
            r = catalog.action(action, d)
            inventory(True)
            return r

    routes.group(('correct', 'create', 'undo', 'assign'), classify)

    def make_directory(d):
        import documents
        with lock, documents.exclusive():
            return mkdir(d)

    routes.add('mkdir', make_directory)

    def verify(d):
        import structure

        if not isinstance(d['body'], str) or not d['body'].strip():
            raise ValueError('请填写核对后的正文')
        with lock:
            return structure.review(source_path(d['id']), d['h'], int(d['page']), d['body'], int(d['version']))

    routes.add('verify', verify)
