const http = require("node:http");
const ms = require("ms");

function createServer() {
  return http.createServer((request, response) => {
    const routes = {
      "/ready": { ready: true },
      "/": { minute: ms("1m"), library: require("ms/package.json").version },
    };
    const body = Object.hasOwn(routes, request.url) ? routes[request.url] : null;
    response.writeHead(body ? 200 : 404, { "Content-Type": "application/json" });
    response.end(JSON.stringify(body));
  });
}

if (require.main === module) createServer().listen(8080, "0.0.0.0");
module.exports = { createServer };
