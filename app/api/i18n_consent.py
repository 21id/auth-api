"""Consent screen texts, merged into the catalogs in `app.api.i18n`."""

CONSENT: dict[str, dict[str, str]] = {
    "en": {
        "privacy_policy": "Privacy policy",
        "terms_of_use": "Terms of use",
        "sensitive": "Sensitive",
        "group_actions": "Actions through other apps",
        "via_app": "{client} wants to {title} through {provider}",
        "app_reason": "The app says: {reason}",
        "needed": "Needed for this sign-in. To refuse, press {cancel}.",
    },
    "ru": {
        "privacy_policy": "Политика конфиденциальности",
        "terms_of_use": "Условия использования",
        "sensitive": "Важное",
        "group_actions": "Действия через другие приложения",
        "via_app": "{client} хочет: {title} — через {provider}",
        "app_reason": "Приложение объясняет: {reason}",
        "needed": "Без этого разрешения войти нельзя. Чтобы отказаться, нажмите «{cancel}».",
    },
    "uz": {
        "privacy_policy": "Maxfiylik siyosati",
        "terms_of_use": "Foydalanish shartlari",
        "sensitive": "Muhim",
        "group_actions": "Boshqa ilovalar orqali amallar",
        "via_app": "{client} {provider} orqali: {title}",
        "app_reason": "Ilova izohi: {reason}",
        "needed": "Bu kirish uchun zarur. Rad etish uchun «{cancel}» tugmasini bosing.",
    },
    "uz_new": {
        "privacy_policy": "Maxfiylik siyosati",
        "terms_of_use": "Foydalaniş şartlari",
        "sensitive": "Muhim",
        "group_actions": "Boşqa ilovalar orqali amallar",
        "via_app": "{client} {provider} orqali: {title}",
        "app_reason": "Ilova izohi: {reason}",
        "needed": "Bu kiriş uçun zarur. Rad etiş uçun «{cancel}» tugmasini bosing.",
    },
    "tg": {
        "privacy_policy": "Сиёсати махфият",
        "terms_of_use": "Шартҳои истифода",
        "sensitive": "Муҳим",
        "group_actions": "Амалҳо тавассути барномаҳои дигар",
        "via_app": "{client} мехоҳад тавассути {provider}: {title}",
        "app_reason": "Шарҳи барнома: {reason}",
        "needed": "Барои ин воридшавӣ лозим аст. Барои рад кардан «{cancel}»-ро пахш кунед.",
    },
}
