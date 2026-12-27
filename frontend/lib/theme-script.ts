/** Runs in <head> before the first paint, so the wrong theme never flashes. */
export const themeScript = `(function(){try{var c=localStorage.getItem('theme')}catch(e){}
var d=c==='dark'||(c!=='light'&&matchMedia('(prefers-color-scheme: dark)').matches);
document.documentElement.dataset.theme=d?'dark':'light'})()`
