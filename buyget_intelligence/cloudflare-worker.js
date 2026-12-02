const ORIGIN = "https://app.basturma.kiev.ua";
const PREFIX = "/buyget";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === PREFIX) return Response.redirect(new URL(PREFIX + "/" + url.search, url), 308);
    if (!url.pathname.startsWith(PREFIX + "/")) return fetch(request);

    const target = new URL(ORIGIN);
    target.pathname = url.pathname;
    target.search = url.search;
    const upstream = new Request(target, request);
    return fetch(upstream, {redirect: "manual"});
  },
};
