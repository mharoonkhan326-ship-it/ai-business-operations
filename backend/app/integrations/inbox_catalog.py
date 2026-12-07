"""Official inbox capabilities. A platform is connectable only when this app can use a documented messaging API.

Research used for these notes:
- Daraz Open Platform getting started (open.daraz.com) lists OAuth and seller APIs, including a Messaging category, but does not publish the message method names or a webhook schema.
- Lazada documents /im/message/send. That documentation is for Lazada regions, not Daraz.
- Alibaba.com international (ICBU) lists product, category, member, and order-notify APIs. It does not list TradeManager or Message Center read/send.
- AliExpress seller help, updated 2024-12-13, says buyer instant messaging has no API and is not planned as one.
- Shopify staff state that the Messaging API does not let an app read Inbox messages or send automated replies. Ping callbacks were removed.
"""

INBOX_PLATFORMS = [
    {
        "id": "whatsapp",
        "name": "WhatsApp",
        "available": True,
        "customer_inbox": True,
        "note": (
            "Official WhatsApp Cloud API. Link with name and number plus a one-time code, "
            "or save live Meta credentials. A live sender needs your own Meta app."
        ),
    },
    {
        "id": "instagram",
        "name": "Instagram",
        "available": True,
        "customer_inbox": True,
        "note": (
            "Official Instagram Messaging API. The account must be professional. "
            "Other businesses can message you only after Meta app review."
        ),
    },
    {
        "id": "daraz",
        "name": "Daraz",
        "available": True,
        "customer_inbox": False,
        "sales": True,
        "note": (
            "Official Daraz order API. A live sync reads /orders/get and saves those sales here. "
            "The account id is the country code: pk, bd, lk, np, or mm. "
            "This app does not call Daraz chat."
        ),
    },
    {
        "id": "aliexpress",
        "name": "AliExpress",
        "available": True,
        "customer_inbox": False,
        "sales": True,
        "note": (
            "Official AliExpress seller order list. Buyer chat has no API. "
            "A live sync saves orders from aliexpress.trade.seller.orderlist.get. Chat is not connected."
        ),
    },
    {
        "id": "shopify",
        "name": "Shopify",
        "available": True,
        "customer_inbox": False,
        "sales": True,
        "note": (
            "Official Shopify Admin order API for a *.myshopify.com shop. "
            "Shopify Inbox chat is not read. A live sync saves the shop's orders."
        ),
    },
    {
        "id": "messenger",
        "name": "Facebook Messenger",
        "available": True,
        "customer_inbox": True,
        "note": (
            "Official Messenger Platform on a Facebook Page. A live connection needs your Meta app, "
            "a Page access token, and the page id. The development simulator does not call Meta."
        ),
    },
    {
        "id": "telegram",
        "name": "Telegram",
        "available": True,
        "customer_inbox": True,
        "note": (
            "Official Telegram Bot API. A live connection needs the bot token from BotFather and the numeric bot id. "
            "Replies go only to api.telegram.org. The development simulator does not call Telegram."
        ),
    },
    {
        "id": "temu",
        "name": "Temu",
        "available": True,
        "customer_inbox": False,
        "sales": True,
        "note": (
            "Official Temu seller order API. The account id is the region: us, eu, or global. "
            "A live sync needs the app key, app secret, and the access token from Temu Seller Center. "
            "Temu buyer chat is not connected. The assistant answers from this shop's catalog and does not create a Temu order."
        ),
    },
    {
        "id": "tiktok",
        "name": "TikTok Shop",
        "available": True,
        "customer_inbox": False,
        "sales": True,
        "note": (
            "Official TikTok Shop order search. Customer chat is not connected. "
            "A live sync needs the app key, app secret, access token, and shop cipher."
        ),
    },
]


for _platform in INBOX_PLATFORMS:
    _platform.setdefault("sales", False)

MARKETPLACE_CHANNELS = {"daraz", "aliexpress", "shopify", "temu", "tiktok"}
