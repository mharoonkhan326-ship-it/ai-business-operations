"""Detect a customer's language and phrase known replies without changing facts.

Prices, SKUs, order ids, stock counts, and delivery amounts stay in the
placeholders. Only the surrounding sentence is localized.
"""

import re
import unicodedata

from sqlalchemy.orm import Session

from app.models.tables import Business, Conversation
from app.services.billing import month_start
from app.models.tables import UsageRecord
from sqlalchemy import select

LANGUAGES = {
    "en": "English",
    "ur": "Urdu",
    "ur-Latn": "Roman Urdu",
    "hi": "Hindi",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "ar": "Arabic",
    "pt": "Portuguese",
    "it": "Italian",
    "tr": "Turkish",
    "zh-Hans": "Chinese (Simplified)",
    "zh-Hant": "Chinese (Traditional)",
    "ja": "Japanese",
    "ko": "Korean",
    "bn": "Bengali",
    "pa": "Punjabi",
    "fa": "Persian",
    "ru": "Russian",
    "id": "Indonesian",
    "nl": "Dutch",
    "pl": "Polish",
    "th": "Thai",
    "vi": "Vietnamese",
}

TONES = ("professional", "friendly", "premium", "casual", "concise", "formal", "sales", "support")

MARKERS = {
    "es": {"hola", "tienen", "tiene", "camisa", "talla", "cuesta", "cuanto", "precio", "gracias", "quiero", "disponible", "buenos"},
    "fr": {"bonjour", "avez", "vous", "chemise", "taille", "prix", "merci", "disponible", "robe", "noire"},
    "de": {"hallo", "hemd", "groesse", "größe", "verfuegbar", "verfügbar", "preis", "danke", "haben", "schwarzes"},
    "pt": {"ola", "olá", "camisa", "tamanho", "preco", "preço", "obrigado", "voces", "vocês"},
    "it": {"ciao", "camicia", "taglia", "prezzo", "grazie", "disponibile", "avete"},
    "tr": {"merhaba", "gomlek", "gömlek", "beden", "fiyat", "tesekkur", "teşekkür", "var"},
    "id": {"halo", "kemeja", "ukuran", "harga", "terima", "kasih", "ada"},
    "nl": {"hallo", "overhemd", "maat", "prijs", "bedankt", "beschikbaar"},
    "pl": {"dzien", "dzień", "koszula", "rozmiar", "cena", "dziekuje", "dziękuję"},
    "vi": {"chao", "chào", "ao", "áo", "size", "gia", "giá", "khong"},
    "ru": {"привет", "рубашка", "размер", "цена", "есть", "здравствуйте"},
    "ur-Latn": {"ye", "yeh", "kya", "hai", "hain", "mein", "main", "wali", "chahiye", "kitna", "kitne", "qeemat", "qemat", "krdo", "bhai"},
}

PHRASES = (
    ("قميص أسود", "black shirt"),
    ("قميص", "shirt"),
    ("أسود", "black"),
    ("काली शर्ट", "black shirt"),
    ("काली", "black"),
    ("शर्ट", "shirt"),
    ("میڈیم", "medium"),
    ("کیا", "what"),
)

WORD_MAP = {
    "camisa": "shirt",
    "camisas": "shirt",
    "chemise": "shirt",
    "hemd": "shirt",
    "camicia": "shirt",
    "kemeja": "shirt",
    "koszula": "shirt",
    "overhemd": "shirt",
    "gomlek": "shirt",
    "gömlek": "shirt",
    "negra": "black",
    "negro": "black",
    "noire": "black",
    "noir": "black",
    "schwarzes": "black",
    "schwarz": "black",
    "kali": "black",
    "kala": "black",
    "siyah": "black",
    "blanca": "white",
    "blanco": "white",
    "blanche": "white",
    "blanc": "white",
    "mediana": "medium",
    "moyenne": "medium",
    "medio": "medium",
    "mittel": "medium",
    "grande": "large",
    "grand": "large",
    "pequena": "small",
    "pequeña": "small",
    "petite": "small",
    "talla": "size",
    "taille": "size",
    "groesse": "size",
    "größe": "size",
}

COLORS = {"black", "white", "red", "blue", "green", "brown", "pink"}
SIZES = {"small", "medium", "large", "xs", "s", "m", "l", "xl"}

# Frames. Facts such as {price} and {choices} are inserted unchanged.
FRAMES = {
    "en": {
        "ask_variant": "Sure. Which option would you like for {product}? {choices}.",
        "need_contact": "Please share your delivery area, address, and phone number. Delivery areas on file: {areas}.",
        "summary": "Your order total is {total}. That includes delivery of {delivery}. Would you like to confirm?",
        "confirmed": "Your order {order_id} is confirmed. The payment status is unpaid until the business verifies it.",
        "greeting": "Hello, welcome to {business}. I can help with products, prices, stock, and delivery. What are you looking for?",
        "thanks": "You're welcome. Ask whenever you want a product, a price, or delivery details.",
        "catalog": "Here is what we currently sell: {lines}. Which one should I check for you?",
        "help": "I can look up a product, its price, stock, and delivery for {business}. What would you like?",
        "hours": "Our hours are {hours}. I can also check a product for you.",
        "hours_missing": "{business} has not saved opening hours yet. I can still help with products, prices, and delivery.",
        "location": "You can find us at {address}.",
        "location_missing": "{business} has not saved an address yet. I can still help with products and delivery areas.",
        "policy": "{policy}",
        "policy_missing": "That policy is not saved yet. I can still help with products, prices, and delivery.",
        "delivery_info": "We deliver to {lines}. Tell me the area with your order and I will add that charge.",
        "delivery_missing": "{business} has not saved delivery areas yet. I can still check a product and its price.",
        "payment_info": "You can pay by {methods}. I cannot take the payment in this chat.",
        "payment_missing": "{business} has not saved payment methods yet. I can still check products and delivery.",
        "identity": "I am the assistant for {business}. I can check products, prices, stock, and delivery. What would you like?",
        "bye": "Goodbye. Message {business} again whenever you want a product or a price.",
        "chat": "I can help with products, prices, stock, and delivery for {business}. What are you looking for?",
        "not_found": "I don't see that in the catalog. Tell me the product name, or ask what we sell.",
        "out_of_stock": "{product} is currently out of stock. The business still sells it.",
        "discontinued": "{product} is no longer sold.",
        "temporarily_unavailable": "{product} is temporarily unavailable.",
        "pending_verification": "{product} is not verified yet, so I cannot confirm a price or availability.",
        "not_sold": "{product} is not sold by this business.",
        "archived": "{product} is not in the active catalog.",
        "many": "I found more than one product. {lines}",
        "price": "The price of {product} is {price}.",
        "product_detail": "{product} costs {price}. {detail}",
        "shop_about": "{business}: {description} I can also check a product and its price.",
        "product_detail": "{product} is {price}. {detail}",
        "shop_about": "{business}: {detail}",
        "tracking": "Order {order_id} is {order_status}. Payment status is {payment_status}. The saved total is {total}.",
        "no_order": "I cannot find a saved order for you yet.",
        "no_draft": "There is no order summary to confirm yet.",
        "handover_active": "A team member is handling this conversation.",
        "ai_off": "Automatic replies are turned off. A team member can continue this chat.",
        "complaint": "I have asked a team member to review this. I cannot change policies or issue refunds.",
        "handover": "A team member will continue this conversation.",
        "cancelled": "The unsaved order summary was cancelled. No order was created.",
        "cancel_saved": "A saved order can only be cancelled by the business. I have handed this chat to a person.",
        "voice_retry": "I could not understand that voice message. Please type it.",
        "voice_off": "Voice messages are turned off for this business. Please type your message.",
        "unclear": "I am not confident about that language. A team member can help.",
        "notice": "{message}",
        "marketplace_hold": (
            "I cannot agree to that on {platform}. A person must approve refunds, returns, custom prices, "
            "order changes, and trade terms."
        ),
        "marketplace_catalog": (
            "On {platform}, {product} is listed at {price}. Stock on file is {stock}. "
            "I will not create an order in this app for that marketplace."
        ),
    },
    "es": {
        "ask_variant": "¡Hola! Gracias por tu interés. ¿Qué opción te gustaría para {product}? {choices}.",
        "need_contact": "¡Hola! Gracias por tu interés. Comparte tu zona de entrega, dirección y teléfono. Zonas registradas: {areas}.",
        "summary": "¡Hola! Gracias por tu interés. El total de tu pedido es {total}. Incluye un envío de {delivery}. ¿Deseas confirmar?",
        "confirmed": "Tu pedido {order_id} está confirmado. El pago sigue impago hasta que el negocio lo verifique.",
        "not_found": "No encontré ese producto en el catálogo de esta tienda.",
        "many": "Encontré más de un producto. {lines}",
        "price": "¡Hola! Gracias por tu interés. El precio de {product} es {price}.",
        "tracking": "El pedido {order_id} está {order_status}. El pago está {payment_status}. El total guardado es {total}.",
        "no_order": "Todavía no encuentro un pedido guardado.",
        "no_draft": "Todavía no hay un resumen de pedido para confirmar.",
        "handover_active": "Un miembro del equipo está atendiendo esta conversación.",
        "ai_off": "Las respuestas automáticas están desactivadas. Una persona puede continuar.",
        "complaint": "Pedí a una persona del equipo que revise esto. No puedo cambiar políticas ni hacer reembolsos.",
        "handover": "Una persona del equipo continuará esta conversación.",
        "cancelled": "El resumen de pedido no guardado fue cancelado. No se creó un pedido.",
        "cancel_saved": "Un pedido guardado solo lo puede cancelar el negocio. Pasé este chat a una persona.",
        "voice_retry": "No pude entender ese mensaje de voz. Escríbelo, por favor.",
        "voice_off": "Los mensajes de voz están desactivados. Escribe tu mensaje, por favor.",
        "unclear": "No tengo confianza en ese idioma. Una persona del equipo puede ayudar.",
        "notice": "{message}",
    },
    "fr": {
        "ask_variant": "Bonjour ! Merci pour votre intérêt. Quelle option souhaitez-vous pour {product} ? {choices}.",
        "need_contact": "Bonjour ! Merci pour votre intérêt. Indiquez votre zone de livraison, adresse et téléphone. Zones enregistrées : {areas}.",
        "summary": "Bonjour ! Le total de votre commande est {total}. Cela comprend une livraison de {delivery}. Souhaitez-vous confirmer ?",
        "confirmed": "Votre commande {order_id} est confirmée. Le paiement reste impayé jusqu'à vérification par le commerce.",
        "not_found": "Je ne trouve pas ce produit dans le catalogue de cette boutique.",
        "many": "J'ai trouvé plusieurs produits. {lines}",
        "price": "Bonjour ! Merci pour votre intérêt. Le prix de {product} est {price}.",
        "tracking": "La commande {order_id} est {order_status}. Le paiement est {payment_status}. Le total enregistré est {total}.",
        "no_order": "Je ne trouve pas encore de commande enregistrée.",
        "no_draft": "Il n'y a pas encore de résumé à confirmer.",
        "handover_active": "Un membre de l'équipe gère cette conversation.",
        "ai_off": "Les réponses automatiques sont désactivées. Une personne peut continuer.",
        "complaint": "J'ai demandé à une personne de vérifier cela. Je ne peux pas modifier les règles ni faire de remboursement.",
        "handover": "Une personne de l'équipe va continuer cette conversation.",
        "cancelled": "Le résumé non enregistré a été annulé. Aucune commande n'a été créée.",
        "cancel_saved": "Une commande enregistrée ne peut être annulée que par le commerce. J'ai transmis ce chat à une personne.",
        "voice_retry": "Je n'ai pas compris ce message vocal. Écrivez-le, s'il vous plaît.",
        "voice_off": "Les messages vocaux sont désactivés. Écrivez votre message.",
        "unclear": "Je ne suis pas sûr de cette langue. Une personne de l'équipe peut aider.",
        "notice": "{message}",
    },
    "de": {
        "ask_variant": "Hallo! Danke für Ihr Interesse. Welche Option möchten Sie für {product}? {choices}.",
        "need_contact": "Hallo! Bitte nennen Sie Liefergebiet, Adresse und Telefon. Hinterlegte Gebiete: {areas}.",
        "summary": "Ihre Bestellsumme ist {total}. Darin ist eine Lieferung von {delivery} enthalten. Möchten Sie bestätigen?",
        "confirmed": "Ihre Bestellung {order_id} ist bestätigt. Die Zahlung bleibt unbezahlt, bis das Geschäft sie prüft.",
        "not_found": "Ich finde dieses Produkt nicht im Katalog dieses Geschäfts.",
        "many": "Ich habe mehr als ein Produkt gefunden. {lines}",
        "price": "Hallo! Danke für Ihr Interesse. Der Preis von {product} ist {price}.",
        "tracking": "Bestellung {order_id} ist {order_status}. Zahlung ist {payment_status}. Die gespeicherte Summe ist {total}.",
        "no_order": "Ich finde noch keine gespeicherte Bestellung.",
        "no_draft": "Es gibt noch keine Zusammenfassung zum Bestätigen.",
        "handover_active": "Ein Teammitglied bearbeitet dieses Gespräch.",
        "ai_off": "Automatische Antworten sind aus. Eine Person kann weitermachen.",
        "complaint": "Ich habe eine Person um Prüfung gebeten. Ich kann Regeln und Erstattungen nicht ändern.",
        "handover": "Eine Person aus dem Team führt dieses Gespräch weiter.",
        "cancelled": "Die ungespeicherte Zusammenfassung wurde abgebrochen. Es wurde keine Bestellung erstellt.",
        "cancel_saved": "Eine gespeicherte Bestellung kann nur das Geschäft stornieren. Ich habe den Chat an eine Person übergeben.",
        "voice_retry": "Ich konnte die Sprachnachricht nicht verstehen. Bitte schreiben Sie sie.",
        "voice_off": "Sprachnachrichten sind ausgeschaltet. Bitte schreiben Sie Ihre Nachricht.",
        "unclear": "Ich bin bei dieser Sprache nicht sicher. Eine Person kann helfen.",
        "notice": "{message}",
    },
    "ar": {
        "ask_variant": "مرحباً بك! يسعدنا اهتمامك. أي خيار تفضّل لـ {product}؟ {choices}.",
        "need_contact": "مرحباً بك! يرجى إرسال منطقة التوصيل والعنوان ورقم الهاتف. المناطق المسجلة: {areas}.",
        "summary": "مجموع طلبك هو {total}. ويشمل توصيلاً بقيمة {delivery}. هل تؤكد الطلب؟",
        "confirmed": "تم تأكيد طلبك {order_id}. حالة الدفع غير مدفوعة إلى أن يتحقق منها المتجر.",
        "not_found": "لم أجد هذا المنتج في كتالوج هذا المتجر.",
        "many": "وجدت أكثر من منتج. {lines}",
        "price": "مرحباً بك! يسعدنا اهتمامك. سعر {product} هو {price}.",
        "tracking": "الطلب {order_id} حالته {order_status}. الدفع {payment_status}. المجموع المحفوظ هو {total}.",
        "no_order": "لا أجد طلباً محفوظاً بعد.",
        "no_draft": "لا يوجد ملخص طلب لتأكيده بعد.",
        "handover_active": "أحد أفراد الفريق يتابع هذه المحادثة.",
        "ai_off": "الردود التلقائية متوقفة. يمكن لأحد الموظفين المتابعة.",
        "complaint": "طلبت من أحد الموظفين مراجعة هذا. لا أستطيع تغيير السياسات أو تنفيذ المبالغ المستردة.",
        "handover": "سيتابع أحد أفراد الفريق هذه المحادثة.",
        "cancelled": "تم إلغاء ملخص الطلب غير المحفوظ. لم يُنشأ طلب.",
        "cancel_saved": "لا يمكن إلغاء طلب محفوظ إلا من المتجر. سلّمت هذه المحادثة إلى شخص.",
        "voice_retry": "لم أفهم الرسالة الصوتية. يرجى كتابتها.",
        "voice_off": "الرسائل الصوتية متوقفة. يرجى كتابة رسالتك.",
        "unclear": "لست متأكداً من هذه اللغة. يمكن لأحد الموظفين المساعدة.",
        "notice": "{message}",
    },
    "hi": {
        "ask_variant": "नमस्ते! आपकी दिलचस्पी के लिए धन्यवाद। {product} के लिए कौन सा विकल्प चाहिए? {choices}.",
        "need_contact": "कृपया डिलीवरी क्षेत्र, पता और फ़ोन भेजें। दर्ज क्षेत्र: {areas}.",
        "summary": "आपके ऑर्डर का कुल योग {total} है। इसमें {delivery} की डिलीवरी शामिल है। क्या आप पुष्टि करना चाहते हैं?",
        "confirmed": "आपका ऑर्डर {order_id} पक्का हो गया है। भुगतान तब तक unpaid है जब तक दुकान जाँच न कर ले।",
        "not_found": "यह उत्पाद इस दुकान की सूची में नहीं मिला।",
        "many": "एक से अधिक उत्पाद मिले। {lines}",
        "price": "नमस्ते! {product} की कीमत {price} है।",
        "tracking": "ऑर्डर {order_id} की स्थिति {order_status} है। भुगतान {payment_status} है। सहेजा कुल {total} है।",
        "no_order": "अभी कोई सहेजा ऑर्डर नहीं मिला।",
        "no_draft": "पुष्टि के लिए अभी कोई ऑर्डर सारांश नहीं है।",
        "handover_active": "टीम का एक सदस्य यह बातचीत संभाल रहा है।",
        "ai_off": "स्वचालित जवाब बंद हैं। कोई व्यक्ति आगे बात कर सकता है।",
        "complaint": "मैंने एक व्यक्ति से समीक्षा करने को कहा है। मैं नीति या रिफंड नहीं बदल सकता।",
        "handover": "टीम का एक सदस्य यह बातचीत जारी रखेगा।",
        "cancelled": "बिना सहेजा ऑर्डर सारांश रद्द हुआ। कोई ऑर्डर नहीं बना।",
        "cancel_saved": "सहेजा ऑर्डर केवल दुकान रद्द कर सकती है। मैंने यह चैट एक व्यक्ति को दी।",
        "voice_retry": "मैं वह वॉइस संदेश समझ नहीं पाया। कृपया लिखकर भेजें।",
        "voice_off": "वॉइस संदेश बंद हैं। कृपया संदेश लिखें।",
        "unclear": "मुझे इस भाषा पर भरोसा नहीं है। कोई व्यक्ति मदद कर सकता है।",
        "notice": "{message}",
    },
    "ur": {
        "ask_variant": "السلام علیکم! آپ کی دلچسپی کا شکریہ۔ {product} کے لیے کون سا اختیار چاہیے؟ {choices}.",
        "need_contact": "براہ کرم ڈیلیوری کا علاقہ، پتہ اور فون بھیجیں۔ درج علاقے: {areas}.",
        "summary": "آپ کے آرڈر کا کل {total} ہے۔ اس میں {delivery} کی ڈیلیوری شامل ہے۔ کیا آپ تصدیق کرنا چاہتے ہیں؟",
        "confirmed": "آپ کا آرڈر {order_id} تصدیق شدہ ہے۔ ادائیگی unpaid ہے جب تک دکان تصدیق نہ کرے۔",
        "not_found": "یہ چیز اس دکان کی فہرست میں نہیں ملی۔",
        "many": "ایک سے زیادہ چیزیں ملیں۔ {lines}",
        "price": "السلام علیکم! {product} کی قیمت {price} ہے۔",
        "tracking": "آرڈر {order_id} کی حالت {order_status} ہے۔ ادائیگی {payment_status} ہے۔ محفوظ کل {total} ہے۔",
        "no_order": "ابھی کوئی محفوظ آرڈر نہیں ملا۔",
        "no_draft": "تصدیق کے لیے ابھی کوئی خلاصہ نہیں۔",
        "handover_active": "ٹیم کا ایک رکن یہ گفتگو سنبھال رہا ہے۔",
        "ai_off": "خودکار جواب بند ہیں۔ کوئی شخص آگے بات کر سکتا ہے۔",
        "complaint": "میں نے ایک شخص سے جائزہ لینے کو کہا ہے۔ میں پالیسی یا رقم واپسی نہیں بدل سکتا۔",
        "handover": "ٹیم کا ایک رکن یہ گفتگو جاری رکھے گا۔",
        "cancelled": "غیر محفوظ خلاصہ منسوخ ہوا۔ کوئی آرڈر نہیں بنا۔",
        "cancel_saved": "محفوظ آرڈر صرف دکان منسوخ کر سکتی ہے۔ میں نے یہ چیٹ ایک شخص کو دے دی۔",
        "voice_retry": "میں یہ آواز کا پیغام سمجھ نہیں سکا۔ براہ کرم لکھ کر بھیجیں۔",
        "voice_off": "آواز کے پیغام بند ہیں۔ براہ کرم لکھ کر بھیجیں۔",
        "unclear": "مجھے اس زبان پر یقین نہیں۔ کوئی شخص مدد کر سکتا ہے۔",
        "notice": "{message}",
    },
    "ur-Latn": {
        "ask_variant": "Assalam o alaikum! {product} ke liye konsa option chahiye? {choices}.",
        "need_contact": "Apna delivery area, address aur phone bhej dein. Areas: {areas}.",
        "summary": "Aap ke order ka total {total} hai. Is mein {delivery} delivery shamil hai. Confirm karna chahenge?",
        "confirmed": "Aap ka order {order_id} confirm ho gaya hai. Payment unpaid hai jab tak dukaan check na kare.",
        "not_found": "Ye cheez is dukaan ki list mein nahi mili.",
        "many": "Ek se zyada products mili hain. {lines}",
        "price": "Assalam o alaikum! {product} ki qeemat {price} hai.",
        "tracking": "Order {order_id} ki halat {order_status} hai. Payment {payment_status} hai. Mehfuz total {total} hai.",
        "no_order": "Abhi koi mehfuz order nahi mila.",
        "no_draft": "Confirm karne ke liye abhi koi summary nahi.",
        "handover_active": "Team ka ek banda is baat ko sambhal raha hai.",
        "ai_off": "Automatic jawab band hain. Koi insaan aage baat kar sakta hai.",
        "complaint": "Maine ek insaan se review ke liye kaha hai. Main policy ya refund nahi badal sakta.",
        "handover": "Team ka ek banda ye baat aage barhayega.",
        "cancelled": "Jo summary save nahi hui thi wo cancel ho gayi. Koi order nahi bana.",
        "cancel_saved": "Saved order sirf dukaan cancel kar sakti hai. Maine ye chat ek insaan ko de di.",
        "voice_retry": "Main ye voice message samajh nahi saka. Likh kar bhej dein.",
        "voice_off": "Voice messages band hain. Apna message likh kar bhejein.",
        "unclear": "Mujhe is zuban par yaqeen nahi. Koi insaan madad kar sakta hai.",
        "notice": "{message}",
    },
}


def default_language_settings() -> dict:
    return {
        "auto_detect": True,
        "reply_in_customer_language": True,
        "fallback_language": "en",
        "dashboard_language": "en",
        "show_owner_translation": True,
        "disabled_languages": [],
        "tone": "professional",
        "voice_understanding": False,
        "voice_replies": False,
        "typo_tolerance": True,
        "clarify_uncertain_products": True,
        "custom_greeting": "",
        "custom_closing": "",
        "response_length": "standard",
    }


def clean_language_settings(raw: dict, existing: dict | None = None) -> dict:
    from app.core.errors import AppError

    current = default_language_settings()
    if isinstance(existing, dict):
        current.update({key: existing[key] for key in current if key in existing})
    if not isinstance(raw, dict):
        raise AppError("invalid_language_settings", "Language settings must be an object.", 400)
    for key in ("auto_detect", "reply_in_customer_language", "show_owner_translation", "voice_understanding", "voice_replies", "typo_tolerance", "clarify_uncertain_products"):
        if key in raw:
            current[key] = bool(raw[key])
    for key in ("fallback_language", "dashboard_language"):
        if key in raw:
            code = str(raw[key])
            if code not in LANGUAGES:
                raise AppError("invalid_language", "Choose a supported language code.", 400)
            current[key] = code
    if "disabled_languages" in raw:
        disabled = []
        for code in raw["disabled_languages"]:
            if code not in LANGUAGES or code == "en":
                raise AppError("invalid_language", "A disabled language is not supported. English stays available as fallback.", 400)
            if code not in disabled:
                disabled.append(code)
        current["disabled_languages"] = disabled[:40]
    if "tone" in raw:
        tone = str(raw["tone"])
        if tone not in TONES:
            raise AppError("invalid_tone", "That communication style is not supported.", 400)
        current["tone"] = tone
    if "response_length" in raw:
        length = str(raw["response_length"])
        if length not in {"short", "standard"}:
            raise AppError("invalid_length", "Choose a short or standard response length.", 400)
        current["response_length"] = length
    for key in ("custom_greeting", "custom_closing"):
        if key in raw and raw[key] is not None:
            value = str(raw[key]).strip()
            if len(value) > 240:
                raise AppError("value_too_long", f"{key} is too long.", 400)
            current[key] = value
    return current


def settings_for(business: Business) -> dict:
    merged = default_language_settings()
    stored = getattr(business, "language_settings", None) or {}
    if isinstance(stored, dict):
        merged.update({key: stored[key] for key in merged if key in stored})
    return merged


def expand_catalog_query(text: str) -> str:
    expanded = text or ""
    for source, target in PHRASES:
        expanded = expanded.replace(source, f" {target} ")
    tokens = re.split(r"(\W+)", expanded)
    mapped = []
    for token in tokens:
        key = token.casefold()
        mapped.append(WORD_MAP.get(key, token))
    return "".join(mapped)


def color_in(text: str) -> str | None:
    folded = expand_catalog_query(text).casefold()
    for color in COLORS:
        if re.search(rf"\b{color}\b", folded):
            return color
    return None


def _script_language(text: str) -> str | None:
    arabic = False
    urdu = False
    persian = False
    devanagari = False
    bengali = False
    gurmukhi = False
    cjk = False
    traditional = False
    kana = False
    hangul = False
    thai = False
    cyrillic = False
    for char in text:
        code = ord(char)
        if char in "ٹڈڑںے":
            urdu = True
        if char in "پچژگ":
            persian = True
        if "\u0600" <= char <= "\u06FF":
            arabic = True
        elif "\u0900" <= char <= "\u097F":
            devanagari = True
        elif "\u0980" <= char <= "\u09FF":
            bengali = True
        elif "\u0A00" <= char <= "\u0A7F":
            gurmukhi = True
        elif "\u3040" <= char <= "\u30FF":
            kana = True
        elif "\uAC00" <= char <= "\uD7AF":
            hangul = True
        elif "\u0E00" <= char <= "\u0E7F":
            thai = True
        elif "\u0400" <= char <= "\u04FF":
            cyrillic = True
        elif "\u4E00" <= char <= "\u9FFF":
            cjk = True
            if char in "國門體書語":
                traditional = True
        _ = code
    if urdu:
        return "ur"
    if arabic and not persian:
        return "ar"
    if persian and arabic:
        return "fa"
    if arabic:
        return "ar"
    if gurmukhi:
        return "pa"
    if bengali:
        return "bn"
    if devanagari:
        return "hi"
    if kana:
        return "ja"
    if hangul:
        return "ko"
    if thai:
        return "th"
    if cyrillic:
        return "ru"
    if cjk and traditional:
        return "zh-Hant"
    if cjk:
        return "zh-Hans"
    return None


def classify(text: str) -> tuple[str, str]:
    stripped = (text or "").strip()
    if not stripped or not re.search(r"\w", stripped, flags=re.UNICODE):
        return "und", "low"
    script = _script_language(stripped)
    if script:
        return script, "high"
    folded = stripped.casefold()
    words = set(re.findall(r"[a-zà-ÿ']+", folded))
    scores = {code: len(words & markers) for code, markers in MARKERS.items()}
    best = max(scores, key=scores.get)
    best_score = scores[best]
    if best_score >= 2 or (best_score == 1 and best != "ur-Latn"):
        return best, "high" if best_score >= 2 else "medium"
    if re.search(r"[a-z]", folded):
        return "en", "medium"
    return "und", "low"


def choose_language(text: str, conversation: Conversation, business: Business) -> tuple[str, str]:
    settings = settings_for(business)
    previous = (conversation.context or {}).get("customer_language") or ""
    if not settings["auto_detect"]:
        return settings["fallback_language"], "settings"
    code, confidence = classify(text)
    if _size_or_confirm_only(text) and previous in LANGUAGES:
        return previous, "context"
    if confidence == "low" and previous in LANGUAGES:
        return previous, "context"
    if code == "und":
        return (previous if previous in LANGUAGES else settings["fallback_language"]), "low"
    if code in settings["disabled_languages"]:
        return settings["fallback_language"], "disabled"
    return code, confidence


def _size_or_confirm_only(text: str) -> bool:
    folded = expand_catalog_query(text).casefold()
    words = re.findall(r"[a-z0-9]+", folded)
    if not words:
        return False
    allowed = SIZES | {"size", "yes", "confirm", "ok", "si", "oui", "haan", "han", "ji"}
    return all(word in allowed for word in words)


def render(language: str, key: str, facts: dict, tone: str, greeting: str, closing: str) -> str:
    frames = FRAMES.get(language) or FRAMES["en"]
    template = frames.get(key) or FRAMES["en"][key]
    text = template.format(**facts)
    if language == "en" and tone == "professional" and not greeting and not closing:
        return text
    prefix = ""
    if greeting and key in {"ask_variant", "price", "need_contact", "summary"}:
        prefix = greeting.strip() + " "
    suffix = f" {closing.strip()}" if closing and key in {"ask_variant", "price", "summary"} else ""
    if tone == "concise" and language != "en":
        return text
    return f"{prefix}{text}{suffix}".strip()


def localize(
    db: Session,
    business: Business,
    conversation: Conversation,
    source_text: str,
    key: str,
    facts: dict,
) -> tuple[str, str, str]:
    """Return customer text, language code, and the English text kept for the owner."""

    settings = settings_for(business)
    english = FRAMES["en"][key].format(**facts)
    code, confidence = choose_language(source_text, conversation, business)
    if not settings["reply_in_customer_language"]:
        code = settings["dashboard_language"]
    greeting = "" if settings.get("response_length") == "short" else settings["custom_greeting"]
    closing = "" if settings.get("response_length") == "short" else settings["custom_closing"]
    spoken = render(code, key, facts, settings["tone"], greeting, closing)
    context = dict(conversation.context or {})
    context["customer_language"] = code
    context["language_confidence"] = confidence
    conversation.context = context
    _note_usage(db, business.id, code)
    owner = english if settings["show_owner_translation"] and settings["dashboard_language"] == "en" else spoken
    if settings["dashboard_language"] != "en" and settings["dashboard_language"] in FRAMES:
        owner = render(settings["dashboard_language"], key, facts, "professional", "", "")
    return spoken, code, owner


def owner_gloss(text: str, detected: str, dashboard_language: str) -> str:
    if dashboard_language == detected or detected in {"", "en", "und"}:
        return ""
    name = LANGUAGES.get(detected, detected)
    words = []
    for source, target in PHRASES:
        if source in text and target not in words:
            words.append(target)
    for word in re.findall(r"[A-Za-zÀ-ÿ']+", text):
        mapped = WORD_MAP.get(word.casefold())
        if mapped and mapped not in words:
            words.append(mapped)
    gloss = f"Detected {name}. Original message kept."
    if words:
        gloss += " Catalog words: " + ", ".join(words[:12])
    return gloss


def _note_usage(db: Session, tenant_id, code: str) -> None:
    metric = f"lang_{code}"[:40]
    period = month_start()
    row = db.scalar(
        select(UsageRecord).where(
            UsageRecord.tenant_id == tenant_id,
            UsageRecord.metric == metric,
            UsageRecord.period_start == period,
        )
    )
    if row is None:
        db.add(UsageRecord(tenant_id=tenant_id, period_start=period, metric=metric, quantity=1))
    else:
        row.quantity += 1


def fold_latin(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))
