"""Customer-language replies keep catalog facts unchanged."""

from tests.test_platform import add_shirt, business_headers, create_business, register, set_delivery


def test_spanish_french_arabic_and_roman_urdu_keep_the_database_price(client):
    register(client, "poly@example.com")
    business = create_business(client, "Poly Shop")
    headers = business_headers(client, business["id"])
    set_delivery(client, headers)
    add_shirt(client, headers)
    samples = {
        "es": "Hola, ¿tienen esta camisa negra en talla mediana?",
        "fr": "Bonjour, avez-vous cette chemise noire ?",
        "ar": "هل هذا القميص الأسود متوفر؟",
        "ur-Latn": "Ye shirt medium size mein available hai?",
    }
    expected = {
        "es": "Hola",
        "fr": "Bonjour",
        "ar": "مرحباً",
        "ur-Latn": "Assalam",
    }
    for code, message in samples.items():
        response = client.post("/api/ai/simulate", headers=headers, json={"message": message})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["language"] == code
        assert expected[code] in body["reply"]
        assert "2,300.00" in body["reply"]
        assert "PKR 1.00" not in body["reply"]
        assert body["owner_text"].startswith("Sure.")


def test_a_greeting_is_not_treated_as_a_product(client):
    register(client, "greet@example.com")
    business = create_business(client, "Greeting Shop")
    headers = business_headers(client, business["id"])
    add_shirt(client, headers)
    hello = client.post("/api/ai/simulate", headers=headers, json={"message": "hello"})
    assert hello.status_code == 200, hello.text
    reply = hello.json()["reply"]
    assert "Greeting Shop" in reply
    assert "catalog" not in reply.casefold()
    assert "2,300.00" not in reply
    catalog = client.post("/api/ai/simulate", headers=headers, json={"message": "what do you sell?"})
    assert "Black Shirt" in catalog.json()["reply"]
    assert "2,300.00" in catalog.json()["reply"]
    identity = client.post("/api/ai/simulate", headers=headers, json={"message": "who are you?"})
    assert "Greeting Shop" in identity.json()["reply"]
    assert "2,300.00" not in identity.json()["reply"]
    chat = client.post("/api/ai/simulate", headers=headers, json={"message": "can you help me?"})
    assert "Greeting Shop" in chat.json()["reply"]
    assert "don't see that" not in chat.json()["reply"].casefold()


def test_short_replies_omit_the_optional_greeting(client):
    register(client, "short@example.com")
    business = create_business(client, "Short Shop")
    headers = business_headers(client, business["id"])
    add_shirt(client, headers)
    saved = client.patch(
        "/api/business",
        headers=headers,
        json={"language_settings": {"custom_greeting": "Welcome to the shop.", "response_length": "short"}},
    )
    assert saved.status_code == 200, saved.text
    reply = client.post("/api/ai/simulate", headers=headers, json={"message": "What is the price of the black shirt?"})
    assert reply.status_code == 200, reply.text
    assert "Welcome to the shop." not in reply.json()["reply"]
    assert "2,300.00" in reply.json()["reply"]


def test_customer_can_switch_language_without_changing_the_product(client):
    register(client, "switch@example.com")
    business = create_business(client, "Switch Shop")
    headers = business_headers(client, business["id"])
    set_delivery(client, headers)
    add_shirt(client, headers)
    first = client.post(
        "/api/ai/simulate",
        headers=headers,
        json={"message": "Hola, tienen camisas negras?"},
    )
    assert first.json()["language"] == "es"
    conversation_id = first.json()["conversation_id"]
    second = client.post(
        "/api/ai/simulate",
        headers=headers,
        json={"message": "Large", "conversation_id": conversation_id},
    )
    assert second.json()["language"] == "es"
    assert "zona de entrega" in second.json()["reply"]
    third = client.post(
        "/api/ai/simulate",
        headers=headers,
        json={"message": "What is the price?", "conversation_id": conversation_id},
    )
    assert third.json()["language"] == "en"
    assert "2,300.00" in third.json()["reply"]
    detail = client.get(f"/api/conversations/{conversation_id}", headers=headers)
    original = detail.json()["messages"][0]["content"]
    assert "camisas" in original
    assert detail.json()["messages"][0]["owner_translation"].startswith("Detected Spanish")


def test_voice_message_is_not_invented_when_speech_is_off(client):
    register(client, "voice@example.com")
    business = create_business(client, "Voice Shop")
    headers = business_headers(client, business["id"])
    response = client.post(
        "/api/ai/simulate",
        headers=headers,
        json={"message": "", "media_kind": "audio"},
    )
    assert response.status_code == 200, response.text
    assert "Voice messages are turned off" in response.json()["reply"]


def test_language_settings_are_stored_for_the_business(client):
    register(client, "settings-lang@example.com")
    business = create_business(client, "Lang Shop")
    headers = business_headers(client, business["id"])
    saved = client.patch(
        "/api/business",
        headers=headers,
        json={"language_settings": {"tone": "friendly", "fallback_language": "es", "voice_understanding": True}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["language_settings"]["tone"] == "friendly"
    assert saved.json()["language_settings"]["fallback_language"] == "es"
    assert saved.json()["language_settings"]["reply_in_customer_language"] is True
    voice = client.post("/api/ai/simulate", headers=headers, json={"message": "", "media_kind": "audio"})
    assert "could not understand that voice message" in voice.json()["reply"].lower()
    denied = client.patch(
        "/api/business",
        headers=headers,
        json={"language_settings": {"tone": "pirate"}},
    )
    assert denied.status_code == 400
