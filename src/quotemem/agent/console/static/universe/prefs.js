/* Browser preferences shared by the console and the universe. */
globalThis.QMPrefs = Object.freeze({
  tab: Object.freeze({
    getItem: function (key) {
      try { return window.sessionStorage.getItem(key); } catch (error) { return null; }
    },
    setItem: function (key, value) {
      try { window.sessionStorage.setItem(key, value); } catch (error) { /* unavailable */ }
    },
    removeItem: function (key) {
      try { window.sessionStorage.removeItem(key); } catch (error) { /* unavailable */ }
    }
  }),
  getItem: function (key, fallback) {
    try { return window.localStorage.getItem(key); }
    catch (error) {
      if (fallback) {
        return QMPrefs.tab.getItem(key);
      }
      return null;
    }
  },
  setItem: function (key, value, fallback) {
    try {
      if (value === null) { window.localStorage.removeItem(key); }
      else { window.localStorage.setItem(key, value); }
      return true;
    } catch (error) {
      if (fallback) {
        QMPrefs.tab.setItem(key, value);
      }
      return false;
    }
  }
});
