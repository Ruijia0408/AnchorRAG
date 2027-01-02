'use strict';

// Only registered commands can be dispatched. Modal commands take precedence.
const {registerAction, act} = (() => {
  const handlers = new Map();
  function registerAction(names, handler) {
    for (const name of names.split(' ')) {
      if (handlers.has(name)) throw Error('重复操作 ' + name);
      handlers.set(name, handler);
    }
  }

  async function act(el) {
    const { do: a } = el.dataset;
    if (a === 'close') return dlg.close();
    if (!D && !['diagnose', 'exportDiagnostics', 'folder', 'backups', 'restoreCopy', 'feedback', 'backupMode', 'backupNow', 'modelWizard'].includes(a)) return refresh(true);
    if (dlg.open && Object.hasOwn(dlg.task || {}, a)) return dlg.task[a]();
    return handlers.get(a)?.(el);
  }
  return {registerAction, act};
})();
