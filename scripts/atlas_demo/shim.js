/* Runs before the dashboard's own code. The frame has an opaque origin, so storage is replaced with memory. */
(() => {
  const epoch = Number(location.hash.slice(1)) || Date.now();
  const RealDate = Date;
  const offset = epoch - RealDate.now();
  // Start the clock at the time the fixtures were made, so "2 hours ago" stays true.
  class DemoDate extends RealDate {
    constructor(...args) {
      if (args.length) super(...args);
      else super(RealDate.now() + offset);
    }
    static now() {
      return RealDate.now() + offset;
    }
  }
  window.Date = DemoDate;
  const store = new Map();
  const memory = {
    getItem: (k) => (store.has(String(k)) ? store.get(String(k)) : null),
    setItem: (k, v) => void store.set(String(k), String(v)),
    removeItem: (k) => void store.delete(String(k)),
    clear: () => store.clear(),
  };
  Object.defineProperty(window, "localStorage", { value: memory });
  // Browsers refuse navigator.clipboard in an opaque origin, but still allow the older copy command after a click.
  const writeText = async (text) => {
    const box = document.createElement("textarea");
    box.value = text;
    document.body.append(box);
    box.select();
    document.execCommand("copy");
    box.remove();
  };
  Object.defineProperty(navigator, "clipboard", { value: { writeText } });
  window.confirm = () => true;
  window.open = () => null;
})();
