"""Titles and descriptions of the built-in scopes, in every supported language."""

# ruff: noqa: RUF001 - translated text

TEXTS: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "openid": (
        {
            "en": "Sign you in with 21ID",
            "ru": "Вход через 21ID",
            "uz": "21ID orqali kirish",
            "uz_new": "21ID orqali kiriş",
            "tg": "Воридшавӣ тавассути 21ID",
        },
        {
            "en": "Confirms who you are.",
            "ru": "Подтверждает, что это вы.",
            "uz": "Kimligingizni tasdiqlaydi.",
            "uz_new": "Kimligingizni tasdiqlaydi.",
            "tg": "Шахсияти шуморо тасдиқ мекунад.",
        },
    ),
    "profile": (
        {
            "en": "Your login, name and surname",
            "ru": "Логин, имя и фамилия",
            "uz": "Login, ism va familiya",
            "uz_new": "Login, ism va familiya",
            "tg": "Логин, ном ва насаб",
        },
        {
            "en": "Your School 21 nickname and name.",
            "ru": "Ваш ник и имя в School 21.",
            "uz": "School 21 nikingiz va ismingiz.",
            "uz_new": "School 21 nikingiz va ismingiz.",
            "tg": "Лақаб ва номи шумо дар School 21.",
        },
    ),
    "s21:campus": (
        {
            "en": "Your campus, wave and parallel",
            "ru": "Кампус, волна и параллель",
            "uz": "Kampus, oqim va parallel",
            "uz_new": "Kampus, oqim va parallel",
            "tg": "Кампус, мавҷ ва параллел",
        },
        {
            "en": "Where and with whom you study.",
            "ru": "Где и с кем вы учитесь.",
            "uz": "Qayerda va kimlar bilan o'qiysiz.",
            "uz_new": "Qayerda va kimlar bilan öqiysiz.",
            "tg": "Дар куҷо ва бо киҳо мехонед.",
        },
    ),
    "email": (
        {
            "en": "Your personal e-mail",
            "ru": "Личная почта",
            "uz": "Shaxsiy pochta",
            "uz_new": "Şaxsiy poçta",
            "tg": "Почтаи шахсӣ",
        },
        {
            "en": "The e-mail saved in your 21ID account.",
            "ru": "Почта из вашего аккаунта 21ID.",
            "uz": "21ID akkauntingizdagi pochta.",
            "uz_new": "21ID akkauntingizdagi poçta.",
            "tg": "Почтае, ки дар ҳисоби 21ID сабт шудааст.",
        },
    ),
    "phone": (
        {
            "en": "Your phone number",
            "ru": "Номер телефона",
            "uz": "Telefon raqami",
            "uz_new": "Telefon raqami",
            "tg": "Рақами телефон",
        },
        {
            "en": "The phone number saved in your profile.",
            "ru": "Номер из вашего профиля.",
            "uz": "Profilingizdagi telefon raqami.",
            "uz_new": "Profilingizdagi telefon raqami.",
            "tg": "Рақаме, ки дар профили шумост.",
        },
    ),
    "telegram": (
        {
            "en": "Your Telegram ID",
            "ru": "Telegram ID",
            "uz": "Telegram ID",
            "uz_new": "Telegram ID",
            "tg": "Telegram ID",
        },
        {
            "en": "Lets the app recognise your Telegram account.",
            "ru": "Приложение узнает ваш аккаунт Telegram.",
            "uz": "Ilova Telegram akkauntingizni taniydi.",
            "uz_new": "Ilova Telegram akkauntingizni taniydi.",
            "tg": "Барнома ҳисоби Telegram-и шуморо мешиносад.",
        },
    ),
    "offline_access": (
        {
            "en": "Allow ongoing access",
            "ru": "Разрешить постоянный доступ",
            "uz": "Doimiy ruxsat berish",
            "uz_new": "Doimiy ruxsat beriş",
            "tg": "Иҷозати доимӣ додан",
        },
        {
            "en": "The app can renew access while you are away.",
            "ru": "Приложение сможет продлевать доступ без вас.",
            "uz": "Ilova sizsiz ham ruxsatni yangilay oladi.",
            "uz_new": "Ilova sizsiz ham ruxsatni yangilay oladi.",
            "tg": "Барнома метавонад бе шумо дастрасиро нав кунад.",
        },
    ),
    "directory:read": (
        {
            "en": "Search students",
            "ru": "Искать студентов",
            "uz": "Talabalarni qidirish",
            "uz_new": "Talabalarni qidiriş",
            "tg": "Ҷустуҷӯи донишҷӯён",
        },
        {
            "en": "See the student directory as you do.",
            "ru": "Видеть каталог студентов, как вы.",
            "uz": "Talabalar ro'yxatini siz kabi ko'radi.",
            "uz_new": "Talabalar röyxatini siz kabi köradi.",
            "tg": "Рӯйхати донишҷӯёнро мисли шумо мебинад.",
        },
    ),
    "contacts:read": (
        {
            "en": "Read your contacts",
            "ru": "Видеть ваши контакты",
            "uz": "Kontaktlaringizni ko'rish",
            "uz_new": "Kontaktlaringizni köriş",
            "tg": "Дидани тамосҳои шумо",
        },
        {
            "en": "The contacts saved in your profile.",
            "ru": "Контакты из вашего профиля.",
            "uz": "Profilingizdagi kontaktlar.",
            "uz_new": "Profilingizdagi kontaktlar.",
            "tg": "Тамосҳои профили шумо.",
        },
    ),
    "communities:read": (
        {
            "en": "See your communities",
            "ru": "Видеть ваши сообщества",
            "uz": "Jamoalaringizni ko'rish",
            "uz_new": "Jamoalaringizni köriş",
            "tg": "Дидани ҷамъиятҳои шумо",
        },
        {
            "en": "The communities you belong to.",
            "ru": "Сообщества, в которых вы состоите.",
            "uz": "Siz a'zo bo'lgan jamoalar.",
            "uz_new": "Siz a'zo bölgan jamoalar.",
            "tg": "Ҷамъиятҳое, ки шумо аъзои онҳоед.",
        },
    ),
    "card:read": (
        {
            "en": "See your 21ID card",
            "ru": "Видеть вашу карту 21ID",
            "uz": "21ID kartangizni ko'rish",
            "uz_new": "21ID kartangizni köriş",
            "tg": "Дидани корти 21ID-и шумо",
        },
        {
            "en": "Your card number and status.",
            "ru": "Номер и статус карты.",
            "uz": "Karta raqami va holati.",
            "uz_new": "Karta raqami va holati.",
            "tg": "Рақам ва ҳолати корт.",
        },
    ),
    "school:read": (
        {
            "en": "See your School 21 study data",
            "ru": "Видеть ваши учебные данные School 21",
            "uz": "School 21 dagi o'qish ma'lumotlaringizni ko'rish",
            "uz_new": "School 21 dagi öqiş ma'lumotlaringizni köriş",
            "tg": "Дидани маълумоти таҳсили шумо дар School 21",
        },
        {
            "en": "Profile, projects, points, XP history, skills, coalition and badges.",
            "ru": "Профиль, проекты, поинты, история XP, навыки, коалиция и значки.",
            "uz": "Profil, loyihalar, poyntlar, XP tarixi, ko'nikmalar, koalitsiya va nishonlar.",
            "uz_new": "Profil, loyihalar, poyntlar, XP tarixi, könikmalar, koalitsiya va nişonlar.",
            "tg": "Профил, лоиҳаҳо, поинтҳо, таърихи XP, малакаҳо, коалитсия ва нишонҳо.",
        },
    ),
    "school:logtime:read": (
        {
            "en": "See your time on campus",
            "ru": "Видеть ваше время в кампусе",
            "uz": "Kampusdagi vaqtingizni ko'rish",
            "uz_new": "Kampusdagi vaqtingizni köriş",
            "tg": "Дидани вақти шумо дар кампус",
        },
        {
            "en": "Your weekly average logtime at School 21.",
            "ru": "Ваш средний логтайм по неделям в School 21.",
            "uz": "School 21 dagi haftalik o'rtacha logtime.",
            "uz_new": "School 21 dagi haftalik örtaça logtime.",
            "tg": "Логтайми миёнаи ҳарҳафтаинаи шумо дар School 21.",
        },
    ),
    "school:feedback:read": (
        {
            "en": "See your peer review ratings",
            "ru": "Видеть ваши оценки за проверки",
            "uz": "Peer review baholaringizni ko'rish",
            "uz_new": "Peer review baholaringizni köriş",
            "tg": "Дидани баҳоҳои peer review-и шумо",
        },
        {
            "en": "Average scores peers gave you, without their names.",
            "ru": "Средние оценки от других студентов, без их имён.",
            "uz": "Boshqa talabalar qo'ygan o'rtacha baholar, ismlarisiz.",
            "uz_new": "Boşqa talabalar qöygan örtaça baholar, ismlarisiz.",
            "tg": "Баҳоҳои миёнаи донишҷӯёни дигар, бе номи онҳо.",
        },
    ),
    "ai:use": (
        {
            "en": "Use AI in this app",
            "ru": "Использовать ИИ в этом приложении",
            "uz": "Bu ilovada sun'iy intellektdan foydalanish",
            "uz_new": "Bu ilovada sun'iy intellektdan foydalaniş",
            "tg": "Истифодаи зеҳни сунъӣ дар ин барнома",
        },
        {
            "en": "This app uses AI. What you write there is sent to Anthropic.",
            "ru": "Приложение использует ИИ. То, что вы там пишете, отправляется в Anthropic.",
            "uz": (
                "Ilova sun'iy intellektdan foydalanadi. "
                "U yerda yozganlaringiz Anthropic'ga yuboriladi."
            ),
            "uz_new": (
                "Ilova sun'iy intellektdan foydalanadi. "
                "U yerda yozganlaringiz Anthropic'ga yuboriladi."
            ),
            "tg": (
                "Барнома аз зеҳни сунъӣ истифода мебарад. "
                "Он чи шумо дар он менависед, ба Anthropic фиристода мешавад."
            ),
        },
    ),
    "school:students:read": (
        {
            "en": "See study data of all students",
            "ru": "Видеть учебные данные всех студентов",
            "uz": "Barcha talabalarning o'qish ma'lumotlarini ko'rish",
            "uz_new": "Barça talabalarning öqiş ma'lumotlarini köriş",
            "tg": "Дидани маълумоти таҳсили ҳамаи донишҷӯён",
        },
        {
            "en": (
                "Campuses, students, their projects, points, XP "
                "history and coalitions in School 21."
            ),
            "ru": "Кампусы, студенты, их проекты, поинты, история XP и коалиции в School 21.",
            "uz": (
                "School 21 dagi kampuslar, talabalar, ularning loyihalari, "
                "poyntlari, XP tarixi va koalitsiyalari."
            ),
            "uz_new": (
                "School 21 dagi kampuslar, talabalar, ularning loyihalari, "
                "poyntlari, XP tarixi va koalitsiyalari."
            ),
            "tg": (
                "Кампусҳо, донишҷӯён, лоиҳаҳо, поинтҳо, таърихи XP ва "
                "коалитсияҳои онҳо дар School 21."
            ),
        },
    ),
    "messages:send": (
        {
            "en": "Send messages in your name",
            "ru": "Отправлять сообщения от вашего имени",
            "uz": "Sizning nomingizdan xabar yuborish",
            "uz_new": "Sizning nomingizdan xabar yuboriş",
            "tg": "Фиристодани паём аз номи шумо",
        },
        {
            "en": "Other students will see you as the sender.",
            "ru": "Другие студенты увидят, что это вы.",
            "uz": "Boshqa talabalar sizni yuboruvchi deb ko'radi.",
            "uz_new": "Boşqa talabalar sizni yuboruvçi deb köradi.",
            "tg": "Донишҷӯёни дигар шуморо фиристанда мебинанд.",
        },
    ),
    "messages:moderated": (
        {
            "en": "Send thanks and greetings through moderation",
            "ru": "Отправлять благодарности и поздравления с модерацией",
            "uz": "Moderatsiya orqali minnatdorchilik va tabriklar yuborish",
            "uz_new": "Moderatsiya orqali minnatdorçilik va tabriklar yuboriş",
            "tg": "Фиристодани сипосу табрикҳо тавассути тафтиш",
        },
        {
            "en": "An administrator reads each message before it is delivered.",
            "ru": "Администратор читает каждое сообщение перед доставкой.",
            "uz": "Har bir xabarni yetkazishdan oldin administrator o'qiydi.",
            "uz_new": "Har bir xabarni yetkaziştan oldin administrator öqiydi.",
            "tg": "Ҳар паёмро пеш аз расонидан маъмур мехонад.",
        },
    ),
    "messages:images": (
        {
            "en": "Add pictures to its messages",
            "ru": "Добавлять картинки в сообщения",
            "uz": "Xabarlariga rasm qo'shish",
            "uz_new": "Xabarlariga rasm qöşiş",
            "tg": "Илова кардани расм ба паёмҳо",
        },
        {
            "en": "A 21ID administrator grants this to a named app; nobody reviews each picture.",
            "ru": "Разрешение выдаёт администратор 21ID; каждую картинку никто не проверяет.",
            "uz": "Ruxsatni 21ID administratori beradi; har bir rasm tekshirilmaydi.",
            "uz_new": "Ruxsatni 21ID administratori beradi; har bir rasm tekşirilmaydi.",
            "tg": "Иҷозатро маъмури 21ID медиҳад; ҳар расм тафтиш намешавад.",
        },
    ),
    "apps:manage": (
        {
            "en": "Manage your apps",
            "ru": "Управлять вашими приложениями",
            "uz": "Ilovalaringizni boshqarish",
            "uz_new": "Ilovalaringizni boşqariş",
            "tg": "Идоракунии барномаҳои шумо",
        },
        {
            "en": "Create and change apps in your name.",
            "ru": "Создавать и менять приложения от вашего имени.",
            "uz": "Sizning nomingizdan ilova yaratadi va o'zgartiradi.",
            "uz_new": "Sizning nomingizdan ilova yaratadi va özgartiradi.",
            "tg": "Аз номи шумо барнома месозад ва тағйир медиҳад.",
        },
    ),
}
