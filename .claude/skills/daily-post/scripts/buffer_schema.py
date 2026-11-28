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

POST_STATUS = """
query PostStatus($id: PostId!) {
  post(input: { id: $id }) {
    __typename
    ... on PostSuccess { post { id status sentAt error { message } } }
    ... on ChannelReconnectRequired { message channelId }
  }
}"""

DAILY_LIMIT = """
query Limits($ids: [ChannelId!]!) {
  dailyPostingLimits(input: { channelIds: $ids }) { channelId isAtLimit scheduled }
}"""

YOUTUBE_CATEGORY_SCIENCE_TECH = "28"      # from the CreatePost docs' YouTube category list (27 = Education)


def build_input(cfg, manifest, channel, url, channel_id):
    b = cfg["buffer"]; ai = bool(b.get("ai_generated_flag", True))
    inp = {"text": manifest["caption"], "channelId": channel_id, "schedulingType": "automatic", "mode": b.get("mode", "addToQueue"),
           "assets": [{"video": {"url": url, "metadata": {"thumbnailOffset": int(manifest["cover_offset_ms"])}}}]}
    if b.get("save_to_draft", True): inp["saveToDraft"] = True          # safe first test: nothing is published
    if inp["mode"] == "customScheduled": inp["dueAt"] = b["due_at"]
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
