"""Plays the browser through a real Moodle 5.2 LTI 1.3 launch: sign in to Moodle, open the
activity, submit each auto-posting form as the page's script would, stop at the frontend page."""
import json
import os
import sys
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

# The defaults are run.sh; infra/scripts/moodle-demo.sh points them at the public Moodle and the deployment.
MOODLE = os.environ.get("MOODLE", "http://localhost:58081")
TOOL = os.environ.get("TOOL", "http://localhost:58000")
PASSWORD = os.environ.get("E2E_USER_PASSWORD", "E2e-user-pass-1!")
with open(sys.argv[1]) as config_file:
    cfg = json.load(config_file)
username = sys.argv[2]


def send_secure_cookies_to_loopback_tool(request):
    """Browsers treat http://localhost as a secure context and send it the tool's Secure login-binding
    cookie; httpx sends Secure cookies only over https, so add them for a plaintext loopback tool."""
    tool = httpx.URL(TOOL)
    if not (tool.scheme == "http" and tool.host in ("localhost", "127.0.0.1", "::1")
            and (request.url.scheme, request.url.netloc) == (tool.scheme, tool.netloc)):
        return
    secure = [f"{c.name}={c.value}" for c in b.cookies.jar
              if c.secure and c.domain in (tool.host, f"{tool.host}.local") and request.url.path.startswith(c.path)]
    if secure:
        request.headers["cookie"] = "; ".join(filter(None, [request.headers.get("cookie"), *secure]))


def form(html, base):
    f = BeautifulSoup(html, "html.parser").find("form")
    assert f is not None, html[:1500]
    data = {i.get("name"): i.get("value", "") for i in f.find_all("input") if i.get("name")}
    return (f.get("method") or "get").lower(), urljoin(str(base), f.get("action") or str(base)), data


with httpx.Client(follow_redirects=False, timeout=30, event_hooks={"request": [send_secure_cookies_to_loopback_tool]}) as b:
    page = b.get(f"{MOODLE}/login/index.php")
    token = BeautifulSoup(page.text, "html.parser").find("input", {"name": "logintoken"})["value"]
    signed_in = b.post(f"{MOODLE}/login/index.php", data={"username": username, "password": PASSWORD, "logintoken": token})
    assert signed_in.status_code == 303 and "testsession" in signed_in.headers["location"], signed_in.headers

    launch = b.get(f"{MOODLE}/mod/lti/launch.php", params={"id": cfg["cmid"]})
    method, action, data = form(launch.text, launch.url)
    print("1. Moodle initiates login:", method.upper(), action, sorted(data))
    r = b.request(method.upper(), action, **({"data": data} if method == "post" else {"params": data}))
    print("2. tool answers", r.status_code, "->", r.headers.get("location", "")[:80])
    if r.status_code != 302:
        print(r.text[:500]); sys.exit(1)
    auth = b.get(r.headers["location"])
    method, action, data = form(auth.text, auth.url)
    print("3. Moodle posts back:", method.upper(), action, sorted(data))
    r = b.post(action, data=data)
    print("4. tool answers", r.status_code)
    if r.status_code != 303:
        print(BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True)[:300]); sys.exit(2)
    location = urlparse(r.headers["location"])
    print("   ->", f"{location.scheme}://{location.netloc}{location.path}", "fragment keys", sorted(parse_qs(location.fragment)))
    code = parse_qs(location.fragment)["code"][0]
    session = b.post(f"{TOOL}/api/lti/session", json={"code": code})
    print("5. session", session.status_code)
    body = session.json()
    if os.environ.get("TOKEN_FILE"):  # for a caller that goes on as this user, e.g. publishing to Moodle
        with open(os.environ["TOKEN_FILE"], "w") as token_file:
            token_file.write(body["access_token"])
    bearer = {"Authorization": f"Bearer {body['access_token']}"}
    courses = b.get(f"{TOOL}/api/courses", headers=bearer).json()
    chat = b.get(f"{TOOL}/api/courses/{body['course_id']}/chat/latest", headers=bearer)
    documents = b.get(f"{TOOL}/api/documents", params={"course_id": body["course_id"]}, headers=bearer)
    # Renaming to the same name changes nothing, and answers who may: the owner 200, a co-teacher 403.
    name = next((c["name"] for c in courses if c["id"] == body["course_id"]), "x")
    rename = b.patch(f"{TOOL}/api/courses/{body['course_id']}", json={"name": name}, headers=bearer)
    print(json.dumps({"user": body["user"], "course_id": body["course_id"], "course_role": body["course_role"],
                      "courses": [{"id": c["id"], "name": c["name"]} for c in courses],
                      "chat_latest": chat.status_code, "documents": documents.status_code,
                      "rename": rename.status_code}, ensure_ascii=False))
