"""Buffer GraphQL documents, written from Buffer's official API docs (developers.buffer.com, read 2026-11-28):
  endpoint   POST https://api.buffer.com   headers: Authorization: Bearer <key>, Content-Type: application/json
  createPost input: text, channelId, schedulingType (automatic|notification), mode (addToQueue|customScheduled|shareNext|shareNow), dueAt,
                    assets:[{video:{url, metadata:{thumbnailOffset ms}}}], metadata:{instagram|tiktok|youtube:{...}}, saveToDraft
  result     union: PostActionSuccess{post} | MutationError{message}   (errors come back as data, not HTTP codes)
  post query post(input:{id}) -> PostSuccess{post} | ChannelReconnectRequired{message, channelId};  PostStatus: draft|error|needs_approval|scheduled|sending|sent
  limits     dailyPostingLimits(input:{channelIds}) {channelId isAtLimit scheduled}
STATUS: untested against the live API (no key in the build session). config.buffer.schema_verified stays false until the owner
approves ONE test (save_to_draft=true first) and it works.
"""
CREATE_POST = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status dueAt } }
    ... on MutationError { message }
  }
}"""

POST_DETAIL = """
query PostDetail($id: PostId!) {
  post(input: { id: $id }) {
    __typename
    ... on PostSuccess { post { id status text sentAt dueAt externalLink error { message }
      metadata { ... on YoutubePostMetadata { privacy isAiGenerated } ... on TiktokPostMetadata { isAiGenerated } } } }
    ... on ChannelReconnectRequired { message channelId }
  }
}"""

POST_STATUS = """
query PostStatus($id: PostId!) {
  post(input: { id: $id }) {
    __typename
    ... on PostSuccess { post { id status sentAt error { message } } }
    ... on ChannelReconnectRequired { message channelId }
  }
}"""

FIND_POSTS = """
query Find($org: OrganizationId!, $ids: [ChannelId!]!) {
  posts(first: 50, input: { organizationId: $org, filter: { channelIds: $ids } }) {
    edges { node { id status text createdAt externalLink } }
  }
}"""

CHANNELS = """
query Channels {
  account { organizations { id name } }
}"""

CHANNELS_OF = """
query ChannelsOf($org: OrganizationId!) {
  channels(input: { organizationId: $org }) { id name displayName service type isQueuePaused hasActiveMemberDevice }
}"""

DAILY_LIMIT = """
query Limits($ids: [ChannelId!]!) {
  dailyPostingLimits(input: { channelIds: $ids }) { channelId isAtLimit scheduled }
}"""

YOUTUBE_CATEGORY_SCIENCE_TECH = "28"      # from the CreatePost docs' YouTube category list (27 = Education)


def build_input(cfg, manifest, channel, url, channel_id):
    b = cfg["buffer"]; ai = bool(b.get("ai_generated_flag", True))
    inp = {"text": (manifest.get("captions") or {}).get(channel) or manifest["caption"], "channelId": channel_id, "schedulingType": "automatic", "mode": b.get("mode", "addToQueue"),
           "assets": [{"video": {"url": url, "metadata": {"thumbnailOffset": int(manifest["cover_offset_ms"])}}}]}
    if b.get("save_to_draft", False): inp["saveToDraft"] = True         # only for explicit draft tests
    if manifest.get("publish_at"): inp["mode"] = "customScheduled"; inp["dueAt"] = manifest["publish_at"]       # auto planner: exact slot, UTC ISO
    elif manifest.get("mode_override"): inp["mode"] = manifest["mode_override"]
    if inp["mode"] == "customScheduled" and "dueAt" not in inp: inp["dueAt"] = b["due_at"]
    if channel == "youtube":
        inp["metadata"] = {"youtube": {"title": manifest["title"][:100], "categoryId": b.get("youtube_category_id", YOUTUBE_CATEGORY_SCIENCE_TECH),
                                       "type": "short", "privacy": "public", "madeForKids": False, "isAiGenerated": ai}}
        inp["assets"][0]["video"].pop("metadata")                       # thumbnailOffset applies to Instagram, TikTok, Pinterest only
    elif channel == "tiktok":
        inp["metadata"] = {"tiktok": {"isAiGenerated": ai}}
    elif channel == "instagram":
        inp["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True, "isAiGenerated": ai}}
    return inp


def _data(resp):
    if resp.get("errors"): raise RuntimeError("Buffer GraphQL error: " + "; ".join(str(e.get("message", "?")) for e in resp["errors"])[:300])
    return resp["data"]


def create_post(client, manifest, channel, url, channel_id):
    lim = _data(client.call(DAILY_LIMIT, {"ids": [channel_id]}))["dailyPostingLimits"]
    if lim and lim[0].get("isAtLimit"): raise RuntimeError(f"Buffer says the daily posting limit is reached for {channel}")
    out = _data(client.call(CREATE_POST, {"input": build_input(client.c, manifest, channel, url, channel_id)}))["createPost"]
    if "post" not in out: raise RuntimeError("Buffer refused the post: " + str(out.get("message", "unknown"))[:200])
    return out["post"]["id"]


def post_status(client, post_id):
    out = _data(client.call(POST_STATUS, {"id": post_id}))["post"]
    if out.get("__typename") != "PostSuccess": raise RuntimeError("cannot read post: " + str(out.get("message", out.get("__typename")))[:200])
    return out["post"]["status"]


def find_post(client, channel_id, caption, url):
    """Look for a post Buffer already has for this channel with the same caption (used to resolve an ambiguous create)."""
    org = client.c["buffer"].get("organization_id")
    if not org: raise RuntimeError("config.buffer.organization_id is not set")
    edges = _data(client.call(FIND_POSTS, {"org": org, "ids": [channel_id]}))["posts"]["edges"]
    for e in edges:
        n = e["node"]
        if n["text"].strip() == caption.strip(): return n
    return None


def list_channels(client):
    """Read-only. Returns [(org_id, org_name, [channel dicts])]. Prints nothing secret."""
    orgs = _data(client.call(CHANNELS, {}))["account"]["organizations"]; out = []
    for o in orgs: out.append((o["id"], o["name"], _data(client.call(CHANNELS_OF, {"org": o["id"]}))["channels"]))
    return out


def post_detail(client, post_id):
    out = _data(client.call(POST_DETAIL, {"id": post_id}))["post"]
    if out.get("__typename") != "PostSuccess": raise RuntimeError("cannot read post: " + str(out.get("message", out.get("__typename")))[:200])
    p = out["post"]; md = p.get("metadata") or {}
    return {"status": p["status"], "sent_at": p.get("sentAt"), "due_at": p.get("dueAt"), "text": p.get("text"), "link": p.get("externalLink"), "error": (p.get("error") or {}).get("message"),
            "privacy": md.get("privacy"), "ai": md.get("isAiGenerated")}
