use std::sync::{
    atomic::{AtomicBool, Ordering},
    Once,
};
use tauri::{AppHandle, Manager, WebviewWindow};

const PERF_ENV: &str = "MAESTRO_DESKTOP_PERF";
static ENABLED: AtomicBool = AtomicBool::new(false);
static INITIALIZE: Once = Once::new();

fn ensure_initialized() {
    INITIALIZE.call_once(|| {
        ENABLED.store(
            std::env::var(PERF_ENV).ok().as_deref() == Some("1"),
            Ordering::SeqCst,
        );
    });
}

fn is_enabled() -> bool {
    ensure_initialized();
    ENABLED.load(Ordering::SeqCst)
}

fn apply(window: &WebviewWindow) {
    let script = if is_enabled() { SCRIPT } else { STOP_SCRIPT };
    let _ = window.eval(script);
}

const STOP_SCRIPT: &str = r#"
window.__maestroPerf?.stop()
window.__maestroPerf = null
document.querySelector('[data-maestro-perf]')?.remove()
"#;

const SCRIPT: &str = r#"
(() => {
  const start = () => {
    if (!document.body) return
    window.__maestroPerf?.stop()
    let alive = true
    let lastFrame = 0
    let lastRender = 0
    let deltas = []
    let maxFrame = 0
    let over25 = 0
    let over50 = 0
    let longTasks = 0
    let longTaskMs = 0
    let inputLast = 0
    let inputMax = 0
    let inputTarget = '-'
    let eventLast = 0
    let eventMax = 0
    const observers = []
    const overlay = document.createElement('div')
    overlay.setAttribute('data-maestro-perf', '')
    overlay.style.cssText = 'position:fixed;right:8px;top:8px;z-index:2147483647;pointer-events:none;max-width:calc(100vw - 16px);padding:5px 7px;border-radius:5px;background:rgba(10,10,14,.88);color:#f5f3ff;font:11px/1.35 ui-monospace,monospace;white-space:normal;box-shadow:0 1px 5px #0008'
    document.body.appendChild(overlay)

    const snapshot = () => {
      const sorted = [...deltas].sort((a, b) => a - b)
      const total = deltas.reduce((sum, value) => sum + value, 0)
      const average = deltas.length ? total / deltas.length : 0
      return {
        fps: total ? Math.round(100000 * deltas.length / total) / 100 : 0,
        frame_avg_ms: Math.round(average * 100) / 100,
        frame_p95_ms: Math.round((sorted[Math.floor((sorted.length - 1) * .95)] || 0) * 100) / 100,
        frame_max_ms: Math.round(maxFrame * 100) / 100,
        frames: deltas.length,
        over_25ms: over25,
        over_50ms: over50,
        long_tasks: longTasks,
        long_task_ms: Math.round(longTaskMs),
        long_task_supported: typeof PerformanceObserver !== 'undefined' && !!PerformanceObserver.supportedEntryTypes?.includes('longtask'),
        event_supported: typeof PerformanceObserver !== 'undefined' && !!PerformanceObserver.supportedEntryTypes?.includes('event'),
        input_last_ms: Math.round(inputLast),
        input_max_ms: Math.round(inputMax),
        input_target: inputTarget,
        event_last_ms: Math.round(eventLast),
        event_max_ms: Math.round(eventMax),
        animations: document.getAnimations().length,
        dom_nodes: document.getElementsByTagName('*').length,
        turns: document.querySelectorAll('[data-test="turn"]').length,
        deferred_turns: Array.from(document.querySelectorAll('[data-test="turn"]')).filter((element) => element.childElementCount === 0).length,
        turn_entries: document.querySelectorAll('[data-test="turn-entry"]').length,
        content_visibility_supported: typeof CSS !== 'undefined' && CSS.supports('content-visibility', 'auto'),
        content_visibility_turns: Array.from(document.querySelectorAll('[data-test="turn"]')).filter((element) => getComputedStyle(element).contentVisibility === 'auto').length,
        dpr: window.devicePixelRatio,
        path: location.pathname,
      }
    }
    const render = () => {
      const m = snapshot()
      overlay.textContent = `${m.fps.toFixed(1)} fps | ${m.frame_avg_ms.toFixed(1)} ms | p95 ${m.frame_p95_ms.toFixed(1)} | max ${m.frame_max_ms.toFixed(0)} | >25 ${m.over_25ms} >50 ${m.over_50ms} | ${m.long_task_supported ? `LT ${m.long_tasks}/${m.long_task_ms}ms` : 'LT n/a'} | input ${m.input_last_ms}/${m.input_max_ms}ms | ev ${m.event_last_ms}/${m.event_max_ms}ms | anim ${m.animations}`
    }
    const frame = (now) => {
      if (!alive) return
      if (lastFrame) {
        const delta = now - lastFrame
        deltas.push(delta)
        if (deltas.length > 1200) deltas.shift()
        maxFrame = Math.max(maxFrame, delta)
        if (delta > 25) over25 += 1
        if (delta > 50) over50 += 1
      }
      lastFrame = now
      if (now - lastRender > 500) {
        render()
        lastRender = now
      }
      requestAnimationFrame(frame)
    }
    const onInput = (event) => {
      const started = performance.now()
      const target = event.target instanceof Element ? event.target : null
      inputTarget = target?.closest('[data-test]')?.getAttribute('data-test') || target?.tagName.toLowerCase() || '-'
      requestAnimationFrame(() => requestAnimationFrame(() => {
        inputLast = performance.now() - started
        inputMax = Math.max(inputMax, inputLast)
      }))
    }
    document.addEventListener('pointerdown', onInput, true)
    document.addEventListener('keydown', onInput, true)
    if (typeof PerformanceObserver !== 'undefined') {
      try {
        const observer = new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            longTasks += 1
            longTaskMs += entry.duration
          }
        })
        observer.observe({ type: 'longtask' })
        observers.push(observer)
      } catch {}
      try {
        const observer = new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            eventLast = entry.duration
            eventMax = Math.max(eventMax, eventLast)
          }
        })
        observer.observe({ type: 'event', durationThreshold: 16 })
        observers.push(observer)
      } catch {}
    }
    const report = window.setInterval(() => {
      const metrics = snapshot()
      window.__TAURI_INTERNALS__?.invoke('desktop_perf_metrics', { metrics }).catch(() => {})
      deltas = []
      maxFrame = 0
      over25 = 0
      over50 = 0
      longTasks = 0
      longTaskMs = 0
      inputMax = inputLast
      eventMax = eventLast
    }, 2000)
    window.__maestroPerf = {
      snapshot,
      stop: () => {
        alive = false
        window.clearInterval(report)
        observers.forEach((observer) => observer.disconnect())
        document.removeEventListener('pointerdown', onInput, true)
        document.removeEventListener('keydown', onInput, true)
        overlay.remove()
      },
    }
    requestAnimationFrame(frame)
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true })
  else start()
})()
"#;

#[cfg(target_os = "linux")]
pub fn install(window: &WebviewWindow) {
    ensure_initialized();
    use webkit2gtk::WebViewExt;

    let loaded_window = window.clone();
    let result = window.with_webview(move |platform| {
        platform.inner().connect_load_changed(move |_, event| {
            if matches!(event, webkit2gtk::LoadEvent::Finished) {
                apply(&loaded_window);
            }
        });
    });
    if let Err(error) = result {
        eprintln!("Não foi possível instalar o monitor de desempenho: {error}");
    }
    if is_enabled() {
        apply(window);
    }
}

#[cfg(not(target_os = "linux"))]
pub fn install(window: &WebviewWindow) {
    if is_enabled() {
        apply(window);
    }
}

#[tauri::command]
pub fn desktop_performance_set_enabled(app: AppHandle, enabled: bool) {
    ensure_initialized();
    ENABLED.store(enabled, Ordering::SeqCst);
    for window in app.webview_windows().values() {
        apply(window);
    }
}

#[tauri::command]
pub fn desktop_performance_status(window: WebviewWindow) -> bool {
    let enabled = is_enabled();
    if enabled {
        apply(&window);
    }
    enabled
}

#[tauri::command]
pub fn desktop_perf_metrics(metrics: serde_json::Value) {
    if is_enabled() {
        eprintln!("MAESTRO_PERF {metrics}");
    }
}
