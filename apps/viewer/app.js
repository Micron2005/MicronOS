'use strict';
const img = document.getElementById('img'), st = document.getElementById('status'), p = Micron.params.path || '';
if (!p) st.textContent = 'Open a picture from Files.';
else {
  document.getElementById('name').textContent = '~/' + p;
  Micron.setTitle(p.split('/').pop() + ' — Image Viewer'); Micron.setState({ path: p });
  img.alt = p.split('/').pop();
  img.onload = () => { st.textContent = `${img.naturalWidth} × ${img.naturalHeight} px`; };
  img.onerror = () => { st.textContent = 'This picture could not be opened.'; };
  img.src = '/api/files/raw?path=' + encodeURIComponent(p);   // an <img> never runs a file's script
}
document.getElementById('fit').onclick = (e) => {
  const fit = img.classList.toggle('actual'); e.target.setAttribute('aria-pressed', String(!fit));
  e.target.textContent = fit ? 'Actual size' : 'Fit to window';
};
