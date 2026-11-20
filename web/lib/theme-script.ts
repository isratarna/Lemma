// Server-safe theme constants (no React imports), used by the root layout.

export const THEME_STORAGE_KEY = "marginalia-theme";

/** Inline script for <head>: applies a saved theme before first paint. */
export const THEME_INIT_SCRIPT = `(function(){try{var t=localStorage.getItem("${THEME_STORAGE_KEY}");if(t==="light"||t==="dark")document.documentElement.setAttribute("data-theme",t)}catch(e){}})()`;
