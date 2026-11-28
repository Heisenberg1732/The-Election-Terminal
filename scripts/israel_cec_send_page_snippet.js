// Sends the Central Elections Committee page you are looking at (its HTML, as your browser loaded it) to The Election Terminal running on THIS computer.
// Paste into the browser's developer console (F12 > Console) while the CEC results page is open, press Enter. Nothing is sent anywhere else; the server keeps it only if the page's address is on bechirot.gov.il.
(() => {
  const TARGET = "http://127.0.0.1:8000/api/israel/relay";
  const html = document.documentElement.outerHTML;
  fetch(TARGET, { method: "POST", mode: "no-cors", headers: { "Content-Type": "text/plain" }, body: JSON.stringify({ url: location.href, status: 200, contentType: "text/html", body: html, pageUrl: location.href }) })
    .then(() => console.log(`[send] sent ${html.length.toLocaleString()} characters from ${location.href}`))
    .catch((e) => console.warn("[send] could not reach the local server:", e));
})();
