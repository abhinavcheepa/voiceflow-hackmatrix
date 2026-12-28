// voiceguru.in -> the app on Railway, whose free plan takes no domain of its own.
// Cloudflare: Workers & Pages > Create > paste this > Deploy; then Settings > Domains & Routes: voiceguru.in
// and www.voiceguru.in; then Settings > Variables: EDGE_KEY (Secret), the same text as EDGE_KEY on Railway.
const APP = "voiceflow-hackmatrix-production.up.railway.app";

export default {
  fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname.startsWith("www.") || url.protocol === "http:") {
      url.hostname = url.hostname.replace(/^www\./, "");
      url.protocol = "https:";
      return Response.redirect(url.href, 301);
    }
    url.hostname = APP;
    const forward = new Request(url, request); // keeps method, body, cookies and WebSocket upgrades (calls)
    forward.headers.set("X-Visitor-IP", request.headers.get("CF-Connecting-IP") || "");
    forward.headers.set("X-Edge-Key", env.EDGE_KEY || "");
    return fetch(forward, { redirect: "manual" });
  },
};
