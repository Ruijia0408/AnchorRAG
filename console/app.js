'use strict';

/* ==================== Events, Polling & Bootstrap ==================== */
document.addEventListener('click', async e => {
  const el = e.target.closest('[data-do]');
  if (!el || el.dataset.busy) return;
  el.dataset.busy = '1';
  try {
    await act(el);
  } catch (err) {
    fail(err);
  } finally {
    delete el.dataset.busy;
  }
});

function paintWork() {
  if ($('#workMini')) $('#workMini').innerHTML = compactWork();
  if ($('.hero')) $('.hero').innerHTML = hero();
  if ($('#liveProgress')) detailProgress(true);
  if ($('#state')) $('#state').innerHTML = stateBox();
}

async function poll(brief = false) {
  if (polling || !D) return;
  polling = true;
  const snapshot = D;
  try {
    const wasActive = Boolean(currentWork());
    let p = await api('pulse', {brief});
    if (brief && wasActive && !p.manual.running && !p.monitor.busy) {
      p = await api('pulse');
    }
    // A completed home refresh supersedes any pulse issued against its predecessor.
    if (D !== snapshot) return;
    if (!p.signature) {
      manual = p.manual;
      Object.assign(D.monitor, p.monitor);
      paintWork();
      return;
    }
    showUpdate(p.update);
    const done = manual.running && !p.manual.running;
    const dlDone = D.download?.running && !p.download?.running && p.download?.stage === 'done';
    manual = p.manual;
    D.monitor = p.monitor;
    D.visual = p.visual;
    D.download = p.download || D.download;
    foot();
    window.syncDlBar?.();
    if (done) say(manual.message);
    if (dlDone) say('后台模型下载完成');
    const sig = p.signature.join();
    const finished = wasActive && !currentWork();
    if ($('#liveProgress') && !busy && (finished || done || lastSig !== sig)) {
      await refresh();
    } else if (!dlg.open && !document.hidden && !busy && !$('#dmPopup, #dmName') && !(view==='docs' && ($('.drawer.open') || dragged)) && !document.activeElement?.matches('select,#wbQ') && (finished || done || lastSig !== sig || p.files !== files.size || p.chunks !== D.chunks)) {
      const old = C().log[0]?.seq;
      await refresh();
      if (C().log[0] && old !== C().log[0].seq) say('已归档到 ' + C().log[0].dst);
      if(view==='home') go(view);
      if(view==='docs'){
        if(dlg.open || $('#dmName,#dmPopup,.drawer.open') || dragged || document.activeElement.matches('#wbQ,select')) return;
        go('docs',capturePosition());
      }
      lastSig = sig;
    }
    paintWork();
  } catch (e) {
    fail(e);
  } finally {
    polling = false;
  }
}

$('#refresh').innerHTML = I('refresh-cw');

async function connect() {
  await connectSession();
  api('theme', { dark: document.documentElement.dataset.theme === 'dark' }).catch(() => {});
  await refresh(true);
  await poll();
  window.syncUpdateBar?.();
  if (D.need_setup && !dlg.open) welcome().catch(fail);
}

connect().catch(e => { panel.innerHTML = empty('circle-alert', '无法读取本机数据', e.message, btn('diagnose', '运行诊断') + btn('backups', '备份与恢复')); });
setInterval(() => {
  if (!D || document.hidden) return;
  tick2++;
  const active = Boolean(currentWork() || $('#liveProgress'));
  const period = $('#updateDetails') || D.download?.running ? 3 : active ? 6 : 12;
  if (tick2 % period === 0) poll();
  else if (active || tick2 % 3 === 0) poll(true);
}, 1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
document.addEventListener('keydown', e => {
  if (e.key === '/' && !dlg.open && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '')) {
    e.preventDefault();
    if (view !== 'docs') selectCourse('');
    setTimeout(() => $('#wbQ')?.focus(), 20);
  }
});
