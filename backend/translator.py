"""Multilingual language detection, native weather templates, and translation bridge for NEXUS AI.

Supports Auto-Detect + 27 Indian & major world languages with zero mandatory external API keys:
1. Fast Unicode script + keyword detection.
2. Built-in native weather/risk/tsunami/greeting templates (instant, reliable offline).
3. Optional LLM translation (GEMINI_API_KEY / OPENAI_API_KEY) or TRANSLATE_API_URL / MyMemory bridge.
"""

from __future__ import annotations

import os
import re
from typing import Any, Optional

import httpx

SUPPORTED_LANGUAGES: dict[str, dict[str, str]] = {
    "auto": {"bcp47": "auto", "iso": "auto", "name": "Auto-Detect", "native": "Auto-Detect"},
    # Indian Languages
    "en": {"bcp47": "en-US", "iso": "en", "name": "English", "native": "English"},
    "ta": {"bcp47": "ta-IN", "iso": "ta", "name": "Tamil", "native": "தமிழ்"},
    "hi": {"bcp47": "hi-IN", "iso": "hi", "name": "Hindi", "native": "हिन्दी"},
    "te": {"bcp47": "te-IN", "iso": "te", "name": "Telugu", "native": "తెలుగు"},
    "ml": {"bcp47": "ml-IN", "iso": "ml", "name": "Malayalam", "native": "മലയാളം"},
    "kn": {"bcp47": "kn-IN", "iso": "kn", "name": "Kannada", "native": "ಕನ್ನಡ"},
    "bn": {"bcp47": "bn-IN", "iso": "bn", "name": "Bengali", "native": "বাংলা"},
    "mr": {"bcp47": "mr-IN", "iso": "mr", "name": "Marathi", "native": "मराठी"},
    "gu": {"bcp47": "gu-IN", "iso": "gu", "name": "Gujarati", "native": "ગુજરાતી"},
    "pa": {"bcp47": "pa-IN", "iso": "pa", "name": "Punjabi", "native": "ਪੰਜਾਬੀ"},
    "ur": {"bcp47": "ur-PK", "iso": "ur", "name": "Urdu", "native": "اردو"},
    # World Languages
    "es": {"bcp47": "es-ES", "iso": "es", "name": "Spanish", "native": "Español"},
    "fr": {"bcp47": "fr-FR", "iso": "fr", "name": "French", "native": "Français"},
    "de": {"bcp47": "de-DE", "iso": "de", "name": "German", "native": "Deutsch"},
    "pt": {"bcp47": "pt-BR", "iso": "pt", "name": "Portuguese", "native": "Português"},
    "it": {"bcp47": "it-IT", "iso": "it", "name": "Italian", "native": "Italiano"},
    "nl": {"bcp47": "nl-NL", "iso": "nl", "name": "Dutch", "native": "Nederlands"},
    "ru": {"bcp47": "ru-RU", "iso": "ru", "name": "Russian", "native": "Русский"},
    "ar": {"bcp47": "ar-SA", "iso": "ar", "name": "Arabic", "native": "العربية"},
    "ja": {"bcp47": "ja-JP", "iso": "ja", "name": "Japanese", "native": "日本語"},
    "ko": {"bcp47": "ko-KR", "iso": "ko", "name": "Korean", "native": "한국어"},
    "zh": {"bcp47": "zh-CN", "iso": "zh", "name": "Chinese", "native": "中文"},
    "id": {"bcp47": "id-ID", "iso": "id", "name": "Indonesian", "native": "Bahasa Indonesia"},
    "tr": {"bcp47": "tr-TR", "iso": "tr", "name": "Turkish", "native": "Türkçe"},
    "th": {"bcp47": "th-TH", "iso": "th", "name": "Thai", "native": "ไทย"},
    "vi": {"bcp47": "vi-VN", "iso": "vi", "name": "Vietnamese", "native": "Tiếng Việt"},
    "sw": {"bcp47": "sw-KE", "iso": "sw", "name": "Swahili", "native": "Kiswahili"},
}

# Native-script city aliases so offline intent routing works in Hindi, Japanese, Arabic, etc.
MULTILINGUAL_CITY_ALIASES: dict[str, str] = {
    # Hindi / Devanagari
    "लंदन": "London", "टोक्यो": "Tokyo", "मुंबई": "Mumbai", "बम्बई": "Mumbai",
    "दिल्ली": "New Delhi", "नई दिल्ली": "New Delhi", "चेन्नई": "Chennai",
    "करूर": "Karur", "कोयंबटूर": "Coimbatore", "ऊटी": "Ooty", "उधगमंडलम": "Ooty",
    "बेंगलुरु": "Bengaluru", "बंगलौर": "Bengaluru", "कोलकाता": "Kolkata",
    "दुबई": "Dubai", "सिंगापुर": "Singapore", "न्यूयॉर्क": "New York", "पेरिस": "Paris",
    "सिडनी": "Sydney", "काहिरा": "Cairo", "केप टाउन": "Cape Town",
    # Telugu / Malayalam / Kannada / Bengali
    "లండన్": "London", "టోక్యో": "Tokyo", "చెన్నై": "Chennai", "ముంబై": "Mumbai",
    "ലണ്ടൻ": "London", "ടോക്കിയോ": "Tokyo", "ചെന്നൈ": "Chennai", "കൊച്ചി": "Kochi",
    "ಲಂಡನ್": "London", "ಟೋಕಿಯೊ": "Tokyo", "ಬೆಂಗಳೂರು": "Bengaluru", "ಚೆನ್ನೈ": "Chennai",
    "লন্ডন": "London", "টোকিও": "Tokyo", "কলকাতা": "Kolkata", "চেন্নাই": "Chennai",
    # Japanese / Korean / Chinese
    "東京": "Tokyo", "ロンドン": "London", "パリ": "Paris", "ムンバイ": "Mumbai",
    "ニューヨーク": "New York", "ドバイ": "Dubai", "シンガポール": "Singapore",
    "シドニー": "Sydney", "チェンナイ": "Chennai",
    "도쿄": "Tokyo", "런던": "London", "파리": "Paris", "뉴욕": "New York", "두바이": "Dubai",
    "东京": "Tokyo", "伦敦": "London", "巴黎": "Paris", "纽约": "New York", "迪拜": "Dubai", "新加坡": "Singapore",
    # Arabic / Russian
    "لندن": "London", "طوكيو": "Tokyo", "دبي": "Dubai", "القاهرة": "Cairo",
    "باريس": "Paris", "نيويورك": "New York", "مومباي": "Mumbai", "تشيناي": "Chennai",
    "лондон": "London", "токио": "Tokyo", "париж": "Paris", "дубай": "Dubai",
    "нью-йорк": "New York", "мумбаи": "Mumbai", "сидней": "Sydney", "каир": "Cairo",
    # Spanish/French/German common spellings
    "londres": "London", "tokio": "Tokyo", "nueva york": "New York", "el cairo": "Cairo",
    "dubái": "Dubai", "singapur": "Singapore", "sídney": "Sydney", "ciudad del cabo": "Cape Town",
    "parís": "Paris", "bombay": "Mumbai", "estambul": "Istanbul", "moscú": "Moscow",
}

# Multilingual intent trigger keywords (checked alongside English/Tamil in assistant.py)
MULTILINGUAL_WEATHER_WORDS = (
    "मौसम", "तापमान", "बारिश", "हवा", "आर्द्रता", "వాతావరణం", "ఉష్ణోగ్రత", "వర్షం",
    "കാലാവസ്ഥ", "താപനില", "മഴ", "ಹವಾಮಾನ", "ತಾಪಮಾನ", "ಮಳೆ", "আবহাওয়া", "তাপমাত্রা",
    "हवामान", "पाऊस", "હવામાન", "ਤਾਪਮਾਨ", "موسم", "درجہ حرارت",
    "clima", "tiempo", "temperatura", "lluvia", "météo", "température", "pluie",
    "wetter", "temperatur", "regen", "tempo", "chuva", "meteo", "pioggia", "weer",
    "погода", "температура", "дождь", "الطقس", "حرارة", "مطر",
    "天気", "気温", "雨", "날씨", "기온", "비", "天气", "气温", "雨",
    "cuaca", "suhu", "hujan", "hava", "sıcaklık", "yağmur", "อากาศ", "ฝน",
    "thời tiết", "nhiệt độ", "mưa", "hali ya hewa", "joto", "mvua",
)
MULTILINGUAL_TSUNAMI_WORDS = (
    "सुनामी", "भूकंप", "लहर", "సునామీ", "സുനാമി", "ಸುನಾಮಿ", "সুনামি",
    "تسوناي", "تسونامي", "津波", "地震", "쓰나미", "海啸", "цунами", "tsunami",
)
MULTILINGUAL_RISK_WORDS = (
    "चेतावनी", "खतरा", "अलर्ट", "तूफान", "ప్రమాదం", "హెచ్చరిక", "ಅಪಾಯ", "সতর্কতা",
    "peligro", "alerta", "tormenta", "alerte", "danger", "tempête", "warnung", "sturm",
    "perigo", "pericolo", "опасность", "шторм", "تحذير", "خطر", "عاصفة",
    "警報", "危険", "台風", "경보", "위험", "태풍", "警报", "危险", "台风",
    "bahaya", "peringatan", "tehlike", "uyarı", "cảnh báo", "hatari",
)
MULTILINGUAL_GREETING_WORDS = (
    "नमस्ते", "हेलो", "हाय", "నమస్కారం", "നമസ്കാരം", "ನಮಸ್ಕಾರ", "নমস্কার", "सलाम",
    "hola", "buenos días", "bonjour", "salut", "hallo", "guten tag", "olá", "ciao",
    "привет", "здравствуйте", "مرحبا", "السلام", "こんにちは", "안녕하세요", "你好",
    "halo", "selamat", "merhaba", "สวัสดี", "xin chào", "habari", "jambo",
)

# Built-in native weather response packs (instant, accurate, zero external rate limits)
_NATIVE_PACKS: dict[str, dict[str, str]] = {
    "en": {
        "weather_title": "Current Weather in {city}",
        "temp": "Temperature", "feels": "feels like", "hl": "High / Low Today",
        "hum": "Humidity", "wind": "Wind", "press": "Pressure", "rain": "Rain",
        "obs": "Observed at",
        "greeting": "Hello! Ask me about live weather, 7-day ML forecasts, early danger warnings, tsunami wave origins, climate trends, or city comparisons in any language.",
        "tsunami_title": "Wave-Generation Origin & Coastal Alert (Live USGS M4.5+)",
        "nearest": "Nearest coasts",
        "risk_title": "Early Warning & Risk Overview",
        "alerts_head": "Pre-Danger Early Warnings",
    },
    "ta": {
        "weather_title": "{city} தற்போதைய வானிலை",
        "temp": "வெப்பநிலை", "feels": "உணர்வு", "hl": "அதிக / குறைந்தபட்சம்",
        "hum": "ஈரப்பதம்", "wind": "காற்று", "press": "அழுத்தம்", "rain": "மழை",
        "obs": "பதிவு நேரம்",
        "greeting": "வணக்கம்! உலகின் எந்த நகரத்தின் வானிலை, 7-நாள் ML கணிப்பு, முன்னெச்சரிக்கை அல்லது சுனாமி தகவல்களையும் கேளுங்கள்.",
        "tsunami_title": "சுனாமி அலை உருவாகும் இடம் & எச்சரிக்கை செய்தி (USGS)",
        "nearest": "அருகிலுள்ள கடற்கரைகள்",
        "risk_title": "ஆபத்து & முன்னெச்சரிக்கை சுருக்கம்",
        "alerts_head": "முன்னெச்சரிக்கை அறிவிப்புகள்",
    },
    "hi": {
        "weather_title": "{city} में वर्तमान मौसम",
        "temp": "तापमान", "feels": "महसूस होता है", "hl": "आज अधिकतम / न्यूनतम",
        "hum": "आर्द्रता", "wind": "हवा", "press": "दबाव", "rain": "बारिश",
        "obs": "दर्ज समय",
        "greeting": "नमस्ते! किसी भी भाषा में लाइव मौसम, 7-दिन का AI पूर्वानुमान, तूफान चेतावनी, सुनामी निगरानी या शहरों की तुलना पूछें।",
        "tsunami_title": "सुनामी तरंग उत्पत्ति और तटीय चेतावनी (USGS लाइव)",
        "nearest": "निकटतम तट",
        "risk_title": "प्रारंभिक चेतावनी और जोखिम सारांश",
        "alerts_head": "खतरे से पहले की चेतावनियाँ",
    },
    "te": {
        "weather_title": "{city} లో ప్రస్తుత వాతావరణం",
        "temp": "ఉష్ణోగ్రత", "feels": "అనిపించేది", "hl": "ఈరోజు గరిష్ఠం / కనిష్ఠం",
        "hum": "తేమ", "wind": "గాలి", "press": "పీడనం", "rain": "వర్షం",
        "obs": "సమయం",
        "greeting": "నమస్కారం! ప్రత్యక్ష వాతావరణం, 7-రోజుల AI అంచనా, ముందస్తు హెచ్చరికలు లేదా సునామీ సమాచారాన్ని ఏ భాషలోనైనా అడగండి.",
        "tsunami_title": "సునామీ అలల మూలం & తీరప్రాంత హెచ్చరిక (USGS)",
        "nearest": "సమీప తీరాలు",
        "risk_title": "ముందస్తు హెచ్చరిక & ప్రమాద సమీక్ష",
        "alerts_head": "ముందస్తు హెచ్చరికలు",
    },
    "ml": {
        "weather_title": "{city} ലെ ഇപ്പോഴത്തെ കാലാവസ്ഥ",
        "temp": "താപനില", "feels": "അനുഭവപ്പെടുന്നത്", "hl": "ഇന്ന് ഉയർന്നത് / കുറഞ്ഞത്",
        "hum": "ആർദ്രത", "wind": "കാറ്റ്", "press": "മർദ്ദം", "rain": "മഴ",
        "obs": "സമയം",
        "greeting": "നമസ്കാരം! തത്സമയ കാലാവസ്ഥ, 7-ദിവസത്തെ AI പ്രവചനം, മുന്നറിയിപ്പുകൾ, സുനാമി വിവരങ്ങൾ എന്നിവ ഏത് ഭാഷയിലും ചോദിക്കൂ.",
        "tsunami_title": "സുനാമി തിരമാല ഉത്ഭവ കേന്ദ്രവും മുന്നറിയിപ്പും (USGS)",
        "nearest": "അടുത്തുള്ള തീരങ്ങൾ",
        "risk_title": "മുൻകരുതൽ & അപകടസാധ്യതാ അവലോകനം",
        "alerts_head": "അപകട മുന്നറിയിപ്പുകൾ",
    },
    "kn": {
        "weather_title": "{city} ನಲ್ಲಿ ಪ್ರಸ್ತುತ ಹವಾಮಾನ",
        "temp": "ತಾಪಮಾನ", "feels": "ಅನಿಸುವಿಕೆ", "hl": "ಇಂದು ಗರಿಷ್ಠ / ಕನಿಷ್ಠ",
        "hum": "ತೇವಾಂಶ", "wind": "ಗಾಳಿ", "press": "ಒತ್ತಡ", "rain": "ಮಳೆ",
        "obs": "ಸಮಯ",
        "greeting": "ನಮಸ್ಕಾರ! ಯಾವುದೇ ಭಾಷೆಯಲ್ಲಿ ಲೈವ್ ಹವಾಮಾನ, 7-ದಿನಗಳ AI ಮುನ್ಸೂಚನೆ, ಎಚ್ಚರಿಕೆಗಳು ಅಥವಾ ಸುನಾಮಿ ಮಾಹಿತಿಯನ್ನು ಕೇಳಿ.",
        "tsunami_title": "ಸುನಾಮಿ ಅಲೆ ಉಗಮ ಸ್ಥಳ & ಕರಾವಳಿ ಎಚ್ಚರಿಕೆ (USGS)",
        "nearest": "ಹತ್ತಿರದ ಕರಾವಳಿಗಳು",
        "risk_title": "ಮುನ್ನೆಚ್ಚರಿಕೆ & ಅಪಾಯದ ಅವಲೋಕನ",
        "alerts_head": "ಮುನ್ನೆಚ್ಚರಿಕೆ ಸೂಚನೆಗಳು",
    },
    "bn": {
        "weather_title": "{city}-এর বর্তমান আবহাওয়া",
        "temp": "তাপমাত্রা", "feels": "অনুভূত", "hl": "আজ সর্বোচ্চ / সর্বনিম্ন",
        "hum": "আর্দ্রতা", "wind": "বাতাস", "press": "চাপ", "rain": "বৃষ্টি",
        "obs": "সময়",
        "greeting": "নমস্কার! যেকোনো ভাষায় লাইভ আবহাওয়া, ৭-দিনের AI পূর্বাভাস, সতর্কতা বা সুনামি তথ্য জিজ্ঞাসা করুন।",
        "tsunami_title": "সুনামি ঢেউয়ের উৎস ও উপকূলীয় সতর্কতা (USGS)",
        "nearest": "নিকটতম উপকূল",
        "risk_title": "প্রাথমিক সতর্কতা ও ঝুঁকি সারসংক্ষেপ",
        "alerts_head": "বিপদের আগে সতর্কতা",
    },
    "mr": {
        "weather_title": "{city} मधील सध्याचे हवामान",
        "temp": "तापमान", "feels": "जाणवते", "hl": "आज कमाल / किमान",
        "hum": "आर्द्रता", "wind": "वारा", "press": "दाब", "rain": "पाऊस",
        "obs": "वेळ",
        "greeting": "नमस्कार! कोणत्याही भाषेत थेट हवामान, ७-दिवसांचा AI अंदाज, इशारे किंवा त्सुनामी माहिती विचारा.",
        "tsunami_title": "त्सुनामी लाटांचे उगमस्थान आणि किनारी इशारा (USGS)",
        "nearest": "जवळचे किनारे",
        "risk_title": "पूर्वइशारा आणि जोखीम आढावा",
        "alerts_head": "धोक्यापूर्वीचे इशारे",
    },
    "ur": {
        "weather_title": "{city} کا موجودہ موسم",
        "temp": "درجہ حرارت", "feels": "محسوس ہوتا ہے", "hl": "آج زیادہ / کم",
        "hum": "نمی", "wind": "ہوا", "press": "دباؤ", "rain": "بارش",
        "obs": "وقت",
        "greeting": "السلام علیکم! کسی بھی زبان میں براہِ راست موسم، 7 دن کی پیش گوئی، خطرے کی وارننگ یا سونامی معلومات پوچھیں۔",
        "tsunami_title": "سونامی لہروں کا مرکز اور ساحلی الرٹ (USGS)",
        "nearest": "قریب ترین ساحل",
        "risk_title": "پیشگی وارننگ اور خطرے کا جائزہ",
        "alerts_head": "خطرے سے پہلے کی وارننگز",
    },
    "es": {
        "weather_title": "Clima actual en {city}",
        "temp": "Temperatura", "feels": "sensación térmica", "hl": "Máx / Mín hoy",
        "hum": "Humedad", "wind": "Viento", "press": "Presión", "rain": "Lluvia",
        "obs": "Observado",
        "greeting": "¡Hola! Pregúntame sobre el clima en vivo, pronósticos ML de 7 días, alertas tempranas, tsunamis o comparaciones de ciudades en cualquier idioma.",
        "tsunami_title": "Origen de olas y alerta costera (USGS en vivo)",
        "nearest": "Costas más cercanas",
        "risk_title": "Alerta temprana y resumen de riesgos",
        "alerts_head": "Alertas previas al peligro",
    },
    "fr": {
        "weather_title": "Météo actuelle à {city}",
        "temp": "Température", "feels": "ressenti", "hl": "Max / Min aujourd'hui",
        "hum": "Humidité", "wind": "Vent", "press": "Pression", "rain": "Pluie",
        "obs": "Observé à",
        "greeting": "Bonjour ! Posez-moi des questions sur la météo en direct, les prévisions IA à 7 jours, les alertes précoces ou les tsunamis dans n'importe quelle langue.",
        "tsunami_title": "Origine des vagues et alerte côtière (USGS)",
        "nearest": "Côtes les plus proches",
        "risk_title": "Alerte précoce et aperçu des risques",
        "alerts_head": "Alertes avant danger",
    },
    "de": {
        "weather_title": "Aktuelles Wetter in {city}",
        "temp": "Temperatur", "feels": "gefühlt wie", "hl": "Heute Max / Min",
        "hum": "Luftfeuchtigkeit", "wind": "Wind", "press": "Luftdruck", "rain": "Regen",
        "obs": "Beobachtet",
        "greeting": "Hallo! Frag mich nach Live-Wetter, 7-Tage-KI-Prognosen, Frühwarnungen, Tsunamis oder Städtevergleichen in jeder Sprache.",
        "tsunami_title": "Wellenursprung & Küstenwarnung (USGS Live)",
        "nearest": "Nächste Küsten",
        "risk_title": "Frühwarnung & Risikoübersicht",
        "alerts_head": "Warnungen vor Gefahren",
    },
    "pt": {
        "weather_title": "Clima atual em {city}",
        "temp": "Temperatura", "feels": "sensação térmica", "hl": "Máx / Mín hoje",
        "hum": "Umidade", "wind": "Vento", "press": "Pressão", "rain": "Chuva",
        "obs": "Observado",
        "greeting": "Olá! Pergunte sobre o clima ao vivo, previsões de 7 dias, alertas antecipados, tsunamis ou comparações em qualquer idioma.",
        "tsunami_title": "Origem das ondas e alerta costeiro (USGS)",
        "nearest": "Costas mais próximas",
        "risk_title": "Alerta antecipado e resumo de riscos",
        "alerts_head": "Alertas antes do perigo",
    },
    "it": {
        "weather_title": "Meteo attuale a {city}",
        "temp": "Temperatura", "feels": "percepita", "hl": "Max / Min oggi",
        "hum": "Umidità", "wind": "Vento", "press": "Pressione", "rain": "Pioggia",
        "obs": "Rilevato",
        "greeting": "Ciao! Chiedimi meteo in tempo reale, previsioni AI a 7 giorni, allerte precoci o tsunami in qualsiasi lingua.",
        "tsunami_title": "Origine delle onde e allerta costiera (USGS)",
        "nearest": "Coste più vicine",
        "risk_title": "Allerta precoce e panoramica rischi",
        "alerts_head": "Allerte preventive",
    },
    "ru": {
        "weather_title": "Текущая погода: {city}",
        "temp": "Температура", "feels": "ощущается как", "hl": "Сегодня макс / мин",
        "hum": "Влажность", "wind": "Ветер", "press": "Давление", "rain": "Осадки",
        "obs": "Время",
        "greeting": "Здравствуйте! Спрашивайте о погоде, 7-дневном прогнозе ИИ, ранних предупреждениях и цунами на любом языке.",
        "tsunami_title": "Источник волн и прибрежное оповещение (USGS)",
        "nearest": "Ближайшие берега",
        "risk_title": "Раннее предупреждение и оценка рисков",
        "alerts_head": "Предупреждения об опасности",
    },
    "ar": {
        "weather_title": "الطقس الحالي في {city}",
        "temp": "الحرارة", "feels": "الشعور", "hl": "الأعلى / الأدنى اليوم",
        "hum": "الرطوبة", "wind": "الرياح", "press": "الضغط", "rain": "الأمطار",
        "obs": "وقت الرصد",
        "greeting": "مرحباً! اسألني عن الطقس المباشر أو توقعات الذكاء الاصطناعي لـ 7 أيام أو الإنذارات المبكرة أو التسونامي بأي لغة.",
        "tsunami_title": "موقع تولد الأمواج والتنبيه الساحلي (USGS)",
        "nearest": "أقرب السواحل",
        "risk_title": "الإنذار المبكر وملخص المخاطر",
        "alerts_head": "تنبيهات قبل الخطر",
    },
    "ja": {
        "weather_title": "{city} の現在の天気",
        "temp": "気温", "feels": "体感", "hl": "今日の最高 / 最低",
        "hum": "湿度", "wind": "風速", "press": "気圧", "rain": "降水",
        "obs": "観測時刻",
        "greeting": "こんにちは！世界中のライブ天気、7日間AI予測、早期警戒情報、津波発生源、都市比較をどの言語でも質問できます。",
        "tsunami_title": "津波発生源・沿岸アラート (USGS ライブ)",
        "nearest": "最寄りの沿岸都市",
        "risk_title": "早期警戒・リスク概要",
        "alerts_head": "危険前の早期警戒",
    },
    "ko": {
        "weather_title": "{city} 현재 날씨",
        "temp": "기온", "feels": "체감", "hl": "오늘 최고 / 최저",
        "hum": "습도", "wind": "바람", "press": "기압", "rain": "강수량",
        "obs": "관측 시각",
        "greeting": "안녕하세요! 어떤 언어로든 실시간 날씨, 7일 AI 예보, 조기 경보, 쓰나미 발생지 및 도시 비교를 물어보세요.",
        "tsunami_title": "쓰나미 발생지 및 연안 경보 (USGS)",
        "nearest": "가장 가까운 연안",
        "risk_title": "조기 경보 및 위험 요약",
        "alerts_head": "위험 전 조기 경보",
    },
    "zh": {
        "weather_title": "{city} 当前天气",
        "temp": "气温", "feels": "体感", "hl": "今日最高 / 最低",
        "hum": "湿度", "wind": "风速", "press": "气压", "rain": "降水",
        "obs": "观测时间",
        "greeting": "你好！你可以用任何语言询问全球实时天气、7天AI预测、早期预警、海啸源头或城市对比。",
        "tsunami_title": "海啸波源与沿海警报 (USGS 实时)",
        "nearest": "最近海岸",
        "risk_title": "早期预警与风险概览",
        "alerts_head": "危险来临前预警",
    },
    "id": {
        "weather_title": "Cuaca Saat Ini di {city}",
        "temp": "Suhu", "feels": "terasa seperti", "hl": "Maks / Min Hari Ini",
        "hum": "Kelembapan", "wind": "Angin", "press": "Tekanan", "rain": "Hujan",
        "obs": "Waktu",
        "greeting": "Halo! Tanyakan cuaca langsung, prakiraan AI 7 hari, peringatan dini, tsunami, atau perbandingan kota dalam bahasa apa pun.",
        "tsunami_title": "Asal Gelombang & Peringatan Pesisir (USGS)",
        "nearest": "Pesisir terdekat",
        "risk_title": "Peringatan Dini & Ringkasan Risiko",
        "alerts_head": "Peringatan Sebelum Bahaya",
    },
    "tr": {
        "weather_title": "{city} Güncel Hava Durumu",
        "temp": "Sıcaklık", "feels": "hissedilen", "hl": "Bugün Maks / Min",
        "hum": "Nem", "wind": "Rüzgar", "press": "Basınç", "rain": "Yağış",
        "obs": "Gözlem",
        "greeting": "Merhaba! Herhangi bir dilde canlı hava durumu, 7 günlük AI tahmini, erken uyarı veya tsunami bilgisi sorabilirsiniz.",
        "tsunami_title": "Dalga Kaynağı ve Kıyı Uyarısı (USGS)",
        "nearest": "En yakın kıyılar",
        "risk_title": "Erken Uyarı ve Risk Özeti",
        "alerts_head": "Tehlike Öncesi Uyarılar",
    },
}

_translation_cache: dict[tuple[str, str, str], str] = {}


def get_lang_info(code: str) -> dict[str, str]:
    c = (code or "auto").strip().lower()
    base = c.split("-")[0]
    if c in SUPPORTED_LANGUAGES:
        return SUPPORTED_LANGUAGES[c]
    if base in SUPPORTED_LANGUAGES:
        return SUPPORTED_LANGUAGES[base]
    return SUPPORTED_LANGUAGES["en"]


def get_native_pack(iso_code: str) -> dict[str, str]:
    return _NATIVE_PACKS.get(iso_code, _NATIVE_PACKS["en"])


_LANG_NAME_TO_ISO: dict[str, str] = {
    "english": "en", "eng": "en",
    "tamil": "ta", "thamizh": "ta", "tamizh": "ta", "tanglish": "ta",
    "hindi": "hi", "hinglish": "hi",
    "telugu": "te",
    "malayalam": "ml",
    "kannada": "kn",
    "bengali": "bn", "bangla": "bn",
    "marathi": "mr",
    "gujarati": "gu",
    "punjabi": "pa",
    "urdu": "ur",
    "spanish": "es", "espanol": "es", "español": "es",
    "french": "fr", "francais": "fr", "français": "fr",
    "german": "de", "deutsch": "de",
    "portuguese": "pt", "portugues": "pt", "português": "pt",
    "italian": "it", "italiano": "it",
    "dutch": "nl", "nederlands": "nl",
    "russian": "ru",
    "arabic": "ar",
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh", "mandarin": "zh",
    "indonesian": "id", "bahasa": "id",
    "turkish": "tr",
    "thai": "th",
    "vietnamese": "vi",
    "swahili": "sw",
}

_LANG_NAMES_ALT = "|".join(sorted(_LANG_NAME_TO_ISO.keys(), key=len, reverse=True))
_EXPLICIT_LANG_RE = re.compile(
    rf"(?:\b(?:and\s+)?(?:explain|tell|say|speak|talk|reply|answer|respond|translate|write|give|show|describe)(?:\s+(?:it|this|that|me))?\s+(?:in|to|into)\s+|\bin\s+|\bto\s+)({_LANG_NAMES_ALT})\b"
    rf"|\b({_LANG_NAMES_ALT})\s+(?:la|le|me|mein|m|language|translation|please|pls)\b",
    re.IGNORECASE,
)


def detect_explicit_language_request(text: str) -> Optional[str]:
    """Detect explicit language requests written in English, e.g. 'explain it in tamil' or 'hindi me'."""
    if not text:
        return None
    m = _EXPLICIT_LANG_RE.search(text)
    if not m:
        return None
    name = (m.group(1) or m.group(2) or "").strip().lower()
    return _LANG_NAME_TO_ISO.get(name)


def strip_language_instruction(text: str) -> str:
    """Remove trailing 'and explain it in tamil' / 'in hindi' phrases before intent/city parsing."""
    if not text:
        return text
    cleaned = _EXPLICIT_LANG_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:!?-")
    return cleaned or text


_CONDITION_TRANSLATIONS: dict[str, dict[str, str]] = {
    "ta": {
        "Clear sky": "தெளிவான வானம்",
        "Mainly clear": "பெரும்பாலும் தெளிவான வானம்",
        "Partly cloudy": "பகுதியளவு மேகமூட்டம்",
        "Overcast": "முழு மேகமூட்டம்",
        "Fog": "மூடுபனி",
        "Depositing rime fog": "உறைபனி மூடுபனி",
        "Light drizzle": "லேசான தூறல்",
        "Moderate drizzle": "மிதமான தூறல்",
        "Dense drizzle": "கடும் தூறல்",
        "Slight rain": "லேசான மழை",
        "Moderate rain": "மிதமான மழை",
        "Heavy rain": "கனமழை",
        "Slight rain showers": "லேசான மழைச்சாரல்",
        "Moderate rain showers": "மிதமான மழைச்சாரல்",
        "Violent rain showers": "கடும் மழைச்சாரல்",
        "Thunderstorm": "இடி மின்னலுடன் மழை",
        "Slight snowfall": "லேசான பனிப்பொழிவு",
        "Moderate snowfall": "மிதமான பனிப்பொழிவு",
        "Heavy snowfall": "கடும் பனிப்பொழிவு",
    },
    "hi": {
        "Clear sky": "साफ आसमान",
        "Mainly clear": "अधिकतर साफ आसमान",
        "Partly cloudy": "आंशिक रूप से बादल",
        "Overcast": "घने बादल",
        "Fog": "कोहरा",
        "Light drizzle": "हल्की बूंदाबांदी",
        "Moderate drizzle": "मध्यम बूंदाबांदी",
        "Slight rain": "हल्की बारिश",
        "Moderate rain": "मध्यम बारिश",
        "Heavy rain": "भारी बारिश",
        "Thunderstorm": "गरज के साथ तूफान",
        "Slight snowfall": "हल्की बर्फबारी",
    },
}


def localize_condition(condition: str, iso_code: str) -> str:
    if not condition:
        return ""
    table = _CONDITION_TRANSLATIONS.get(iso_code)
    if table and condition in table:
        return table[condition]
    return condition


def detect_language(text: str, requested_lang: str = "auto") -> str:
    """Return ISO 639-1 language code from explicit request, script, dropdown value, or Latin hints."""
    req = (requested_lang or "auto").strip().lower()
    req_iso = req.split("-")[0] if req != "auto" else "auto"

    # 0. Explicit language instruction inside the message ALWAYS wins (e.g., "explain it in tamil")
    explicit = detect_explicit_language_request(text or "")
    if explicit:
        return explicit

    # 1. Script detection wins when user types directly in a non-Latin script
    t = text or ""
    if any("\u0b80" <= ch <= "\u0bff" for ch in t):
        return "ta"
    if any("\u0900" <= ch <= "\u097f" for ch in t):
        # Differentiate Marathi markers briefly vs Hindi default
        if any(w in t for w in ("हवामान", "पाऊस", "काय", "आहे", "त्सुनामी", "कसे")):
            return "mr"
        return "hi"
    if any("\u0c00" <= ch <= "\u0c7f" for ch in t):
        return "te"
    if any("\u0d00" <= ch <= "\u0d7f" for ch in t):
        return "ml"
    if any("\u0c80" <= ch <= "\u0cff" for ch in t):
        return "kn"
    if any("\u0980" <= ch <= "\u09ff" for ch in t):
        return "bn"
    if any("\u0a80" <= ch <= "\u0aff" for ch in t):
        return "gu"
    if any("\u0a00" <= ch <= "\u0a7f" for ch in t):
        return "pa"
    if any("\u0600" <= ch <= "\u06ff" for ch in t):
        if any(ch in t for ch in ("ے", "ں", "ڈ", "ٹ", "ڑ", "ہ")) or any(w in t for w in ("موسم", "بارش", "السلام")):
            return "ur" if req_iso == "ur" or any(ch in t for ch in ("ے", "ں", "ڈ", "ٹ", "ڑ", "ہ")) else "ar"
        return "ar"
    if any("\u3040" <= ch <= "\u30ff" for ch in t):
        return "ja"
    if any("\uac00" <= ch <= "\ud7af" for ch in t):
        return "ko"
    if any("\u4e00" <= ch <= "\u9fff" for ch in t):
        return "zh"
    if any("\u0400" <= ch <= "\u04ff" for ch in t):
        return "ru"
    if any("\u0e00" <= ch <= "\u0e7f" for ch in t):
        return "th"

    # 2. If user picked a specific language dropdown, honor it!
    if req_iso != "auto" and req_iso in SUPPORTED_LANGUAGES:
        return req_iso

    # 3. Lightweight Latin-script language hints when Auto-Detect is selected
    low = f" {t.lower()} "
    if any(w in low for w in (" hola ", " clima ", " tiempo ", " pronóstico ", " lluvia ", " cómo está ", " en tokio", " buenos días ")):
        return "es"
    if any(w in low for w in (" bonjour ", " météo ", " quel temps ", " pluie ", " salut ", " température à ")):
        return "fr"
    if any(w in low for w in (" hallo ", " wetter ", " wie ist ", " regen ", " vorhersage ", " guten tag ")):
        return "de"
    if any(w in low for w in (" olá ", " chuva ", " previsão ", " como está o tempo ")):
        return "pt"
    if any(w in low for w in (" ciao ", " meteo ", " pioggia ", " che tempo fa ")):
        return "it"
    if any(w in low for w in (" cuaca ", " hujan ", " selamat ", " prakiraan ")):
        return "id"
    if any(w in low for w in (" merhaba ", " hava durumu ", " yağmur ", " tahmin ")):
        return "tr"
    if any(w in low for w in (" thời tiết ", " xin chào ", " nhiệt độ ", " mưa ")):
        return "vi"
    if any(w in low for w in (" habari ", " hali ya hewa ", " jambo ")):
        return "sw"
    return "en"


def extract_multilingual_city_hint(text: str) -> Optional[str]:
    """Return canonical English city name if a native-script alias appears in text."""
    low = (text or "").lower()
    for alias, canonical in MULTILINGUAL_CITY_ALIASES.items():
        if alias in low:
            return canonical
    return None


async def translate_text_optional(text: str, source_iso: str, target_iso: str) -> Optional[tuple[str, str]]:
    """Best-effort translation via optional LLM, self-hosted LibreTranslate, or keyless MyMemory.

    Returns (translated_text, method_label) or None if external translation is unavailable/rate-limited.
    """
    clean = (text or "").strip()
    if not clean or source_iso == target_iso:
        return (clean, "native")
    cache_key = (source_iso, target_iso, clean[:500])
    if cache_key in _translation_cache:
        return (_translation_cache[cache_key], "cached_translation")

    target_name = get_lang_info(target_iso)["name"]

    # 1. Optional LLM (highest quality, works for every language & dialect)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if gemini_key:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key}"
                r = await client.post(
                    url,
                    json={
                        "system_instruction": {"parts": [{"text": f"Translate accurately to {target_name}. Preserve markdown formatting, numbers, units (°C, km/h, mm, hPa), coordinates, and URLs verbatim. Output translation only."}]},
                        "contents": [{"role": "user", "parts": [{"text": clean}]}],
                    },
                )
                if r.status_code == 200:
                    parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    out = "".join(p.get("text", "") for p in parts).strip()
                    if out:
                        _translation_cache[cache_key] = out
                        return (out, "gemini_translate")
            elif openai_key:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                        "messages": [
                            {"role": "system", "content": f"Translate accurately to {target_name}. Preserve markdown formatting, numbers, units, coordinates, and URLs verbatim. Output translation only."},
                            {"role": "user", "content": clean},
                        ],
                        "temperature": 0.1,
                    },
                )
                if r.status_code == 200:
                    out = (r.json()["choices"][0]["message"]["content"] or "").strip()
                    if out:
                        _translation_cache[cache_key] = out
                        return (out, "openai_translate")

            # 2. Optional self-hosted LibreTranslate endpoint (TRANSLATE_API_URL)
            libre_url = os.getenv("TRANSLATE_API_URL", "").strip()
            if libre_url:
                r = await client.post(
                    libre_url.rstrip("/") + "/translate",
                    json={"q": clean, "source": source_iso, "target": target_iso, "format": "text"},
                )
                if r.status_code == 200:
                    out = (r.json().get("translatedText") or "").strip()
                    if out:
                        _translation_cache[cache_key] = out
                        return (out, "libretranslate")

            # 3. Keyless MyMemory bridge (works well on residential networks; gracefully skipped on 429)
            if len(clean) <= 450:
                r = await client.get(
                    "https://api.mymemory.translated.net/get",
                    params={"q": clean, "langpair": f"{source_iso}|{target_iso}"},
                    timeout=5.0,
                )
                if r.status_code == 200:
                    out = ((r.json().get("responseData") or {}).get("translatedText") or "").strip()
                    if out and "MYMEMORY WARNING" not in out.upper():
                        _translation_cache[cache_key] = out
                        return (out, "mymemory")
    except Exception:
        return None
    return None


def list_languages_payload() -> list[dict[str, str]]:
    """Expose supported languages for API consumers and UI."""
    return [
        {"code": k, **v}
        for k, v in SUPPORTED_LANGUAGES.items()
    ]
