"""Распознавание коротких запросов цены и ответы по найденным строкам прайса."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from itertools import chain
from typing import Literal

from src.app.core.avito_catalog import (
    ImportColors, Match, ProductQuery, Scalar, SearchResult, _SIM_LABEL, _compatible_model_keys, attribute_value, console_drive_question,
    canonical_phone_order, console_edition, console_option, console_words, listing_query, mentioned_brands, model_identity_matches,
    model_key, playstation_console, product_spellings,
    product_words, _WATCH_CASE,
)
from src.app.core.avito_bot_engine import (
    ChatContext, _CAPACITY, _ESIM_WORD, _REPLY_MONEY, _capacity, _line_country, _reply_amount, _reply_sim_label, format_price, normalize,
    MIN_QUOTED_PRICE, quoted_prices, trade_in_amounts,
)
from src.app.core.avito_colors import color_candidates, color_key, color_label, color_mentions, color_spans
from src.app.core.avito_purchase import stored_purchase

_PRICE_WORD = re.compile(r"\b(?:цен[ауые]|ценник|по\s*ч[её]м|пач[еёо]м|почом|стоимост\w*|сколько стоит|"
                         r"во что обойд[её]тся|что по деньгам|что на кассе (?:наличными|картой)|какая сумма|какую сумму|финал какой)\b", re.I)
_HOW_MUCH = re.compile(r"\b(?:сколько|скок[ао]?)\b", re.IGNORECASE)
_PRICE_CONFIRMATION = re.compile(
    r"\b(?:(?:финальн|фианльн|окончательн|итогов)\w*\s+(?:цен|стоимост|сумм)\w*|"
    r"(?:цен|стоимост|сумм)\w*\s+(?:финальн|фианльн|окончательн|итогов)\w*|"
    r"(?:финальная|окончательная|итоговая)\s+(?:(?:за|при оплате)\s+)?(?:налич\w*|налом|наликом|картой)|"
    r"(?:это|цена)\s+финал|(?:это|то есть)\s+(?:это\s+)?окончательно\b|цен\w*\s+(?:без обмена|актуальн\w*|не изменилась)|"
    r"цен\w*\s+в\s+объяв\w*[, ]+(?:она\s+)?(?:окончательн|финальн|настоящ|реальн)\w*|"
    r"(?:сверху\s+(?:нич[её](?:го)?|ничо)|без\s+(?:скрытых\s+)?доплат)|"
    r"столько\s+и\s+вс[её])\b", re.I,
)
_ASKED_AMOUNT = re.compile(
    r"\bза\s+(?P<rubles>\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{4,7})(?:\s*(?:руб\w*|₽))?(?![\w/])", re.I,
)
_DOTTED_RUBLES = re.compile(r"(?<![\w.,/])\d{1,3}(?:\.\d{3}){1,2}(?![\w/]|[.,]\d)")
_LISTING_ITEM_REFERENCE = re.compile(r"\b(?:из (?:этого )?(?:объявления|объявы)|из (?:этой )?карточки|по (?:этому|данному) объявлению|"
                                     r"(?:то[тй]?|та|ту|те),?\s+что (?:в (?:объявлении|объяве)|на фото)|"
                                     r"котор\w*\s+(?:тут\s+|здесь\s+)?в объяв(?:лении|е))\b", re.I)
_POINTS_AT_PRODUCT = re.compile(r"\b(?:эту модель|этот товар|этот|эту)\b", re.I)
_RETURN_TO_FAMILY = re.compile(
    r"\b(?:верн(?:усь|емся|уться) к |выбранн\w* )(?P<family>mac (?:mini|studio)|[a-z]+)\b"
)
_ADD_PRODUCT = re.compile(r"\s+(?:и\s+(?:(?:ещ[её]|плюс)\s+)?|плюс\s+|заодно\s+)|[,;\n]+\s*", re.I)
_OWN_TRADE_DETAIL = re.compile(r"\b(?:у (?:мо(?:его|ей)|айфона)|(?:насч[её]т|по|про) \d{2}|мо(?:й|его) (?:айфон\w*|телефон\w*)|"
                               r"сдаваем\w*|на обмен|на сдачу|памят\w* старого)\b", re.I)
_AD_PRICE_REFERENCE = re.compile(r"\b(?:цен\w*|сумм\w*|стоимост\w*)\s+(?:в объяв(?:лении|е)|из объяв(?:ления|ы)|на авито)\b", re.I)
_NON_PRODUCT_AMOUNT = re.compile(
    r"\b(?:цен[ауые]|стоимост\w*)\s+доставк\w*\b|"
    r"\b(?:сколько|скок[ао]?)\s+(?:(?:будет|у вас)\s+)?(?:ждать|ехать|дней|времени|остал\w*|штук|сим|симок|занима\w*|ид[её]т|"
    r"(?:стоит\s+)?доставк\w*)\b", re.IGNORECASE,
)
_TRADE_IN_AMOUNT = re.compile(
    r"\b(?:оцен\w*|примете|выкуп\w*|сдать|сдам|доплат\w*|сколько (?:дадите|за мой)|"
    r"(?:с|по)\s+(?:trade[\s-]*in|трейд[\s-]*ин\w*)|с обменом)\b", re.IGNORECASE,
)
_RETAIL_QUESTION = re.compile(
    r"\b(?:без\s+(?:trade[\s-]*in|трейд[\s-]*ин\w*|обмена)|в розницу|наличными|налом|наликом|за нал(?:ичные)?)\b", re.I,
)
_TRADE_SEPARATOR = re.compile(
    r"(?<=[?!.;])\s+|\n+|,\s*(?=сам[аи]?\s+буду\s+продавать\s+свой)|"
    r"(?:,\s*|\s+)(?=если\s+(?:(?:я|мы|вс[её][ -]таки|вс[её] же|сейчас|потом|принесу|решу)\s+)*"
    r"(?:сда(?:м|ть|дим|ю)|отдам|принесу|обменяю|свой\s+\S+\s+сдам)\b)|"
    r",\s*(?=(?:то\s+)?(?:сколько за|во сколько|сколько (?:тогда )?(?:выйдет|доплат\w*))\b)|"
    r",?\s+но\s+(?=(?:я\s+)?(?:покупаю|куплю|беру|хочу купить)\b)|"
    r"(?:,\s*|\s+(?:и|а)\s+)(?=(?:(?:а|и|можно|могу|ли|я|вам|вы|не|буду|хочу|"
    r"хотел[аи]?\s+бы|потом|затем|еще|ещё|есть|подскажите|скажите|пожалуйста)\s+)*"
    r"(?:сдать|сдавать|сдаю|сдам|со\s+сдачей|примете|принимаете|возьм[её]те|обмен|трейд[\s-]*ин\w*|trade[\s-]*in|"
    r"сколько\s+(?:дадите|за мой)|цен[ауые]|поч[её]м|сколько\s+стоит|гаранти\w*|достав\w*|"
    r"купить|оплат\w*|по карте|картой|наличными|налом|наликом|кредит)\b|"
    r"(?:а\s+|и\s+)?(?:(?:свой|мой|мою|свою)\s+)?(?:айфон\w*|iphone|самсунг\w*|samsung|телефон\w*)\b"
    r"[^,?!.;\n]{0,72}\b(?:сдать|сдам|сдаю|отдаю|отдам|сдавать не буду|примете|возьм[её]те)\b|"
    r"(?!\d+\s*(?:гб|тб|gb|tb)\b|(?:128|256|512|1024|2048|4096)\b)"
    r"[^,?!.;\n]{1,70}\s+(?:поч[её]м|сколько\s+стоит|есть\s+в\s+наличии|"
    r"примете|принимаете|возьм[её]те)\b)", re.I,
)
_TRADE_TOPIC_START = re.compile(
    r"^(?:(?:нет|тогда|лучше|а|и|если|вс[её][ -](?:же|таки)|решу|можно|могу|ли|я|вам|вы|хочу|хотел[аи]?\s+бы|еще|ещё|есть|подскажите|скажите|пожалуйста)\W+)*"
    r"(?:в\s+(?=(?:trade|трейд)))?"
    r"(?:сдать|сдам|сдаю|со\s+сдачей|примете|принимаете|возьм[её]те|выкуп\w*|обмен\w*|трейд[\s-]*ин\w*|trade[\s-]*in|"
    r"сколько\s+(?:дадите|за мо[йеё]))\b", re.I,
)
_DEPENDENT_PRODUCT = re.compile(r"\b(?:чехол\w*|стекл\w*|кабел\w*|адаптер\w*|зарядк\w*|ремонт\w*|замен\w*)\b", re.IGNORECASE)
_COMPARISON = re.compile(r"\b(?:сравн\w*|кажд\w*|только не|кроме|или|не\s+ч[её]рн\w*)\b", re.IGNORECASE)
_BARE_TRADE_IN = re.compile(r"\b(?:trade[\s-]*in|трейд[\s-]*ин\w*|сдать|сдам|сдаю|со\s+сдачей)\b", re.IGNORECASE)
_EXCHANGE_CREDIT = re.compile(r"\bв\s+зач[её]т\b", re.I)
_TRADE_CONTEXT = re.compile(
    r"\b(?:trade[\s-]*in|трейд[\s-]*ин\w*|в\s+зач[её]т|сда(?:ть|ю|ете|ёте|ваем\w*)|сдам|не\s+(?:можем\s+)?прин(?:ять|имаем))\b",
    re.IGNORECASE,
)
_TRADE_DEVICE_REQUEST = re.compile(
    r"(?:для\s+оценки|что\s+(?:вы\s+)?(?:сда[её]те|хотите\s+сдать)|"
    r"(?:напишите|укажите|подскажите)\b[^.!?\n]*(?:модел|устройств|телефон))",
    re.IGNORECASE,
)
_TRADE_CALLBACK = re.compile(
    r"\b(?:мо(?:й|им|его|ему)\s+(?:(?:trade[\s-]*in|трейд[\s-]*ин)\w*|телефон\w*|айфон\w*)|"
    r"(?:сколько\s+(?:дадите\s+)?за|что\s+(?:там\s+)?с)\s+мо(?:й|им|его)|"
    r"(?:за|с)\s+мо(?:й|им|его)\s+(?:сколько|что|(?:trade[\s-]*in|трейд[\s-]*ин)\w*)|"
    r"с\s+уч[её]том\s+(?:моего|(?:такого же )?(?:максимального )?обмена)|оценк[ауи]\s+моего|"
    r"верн[её]мся\s+к\s+обмену|те же данные[^.!?\n]{0,55}\bдоплат\w*|"
    r"мой\s+во\s+сколько\s+оцените|доплат\w*\s+с моим)\b", re.I,
)
_TRADE_CONDITION = re.compile(
    r"\b(?:(?:акб|акк?ум\w*|батаре\w*)\s*[:—-]?\s*(?:(?:вс[её][ -]таки|всего|около)\s+)?(?:100|[1-9]?\d)\b|"
    r"(?:100|[1-9]?\d)\s*%?\s*(?:акб|акк?ум\w*|батаре\w*)\b|"
    r"(?:экран|дисплей|корпус|стекло|акб|аккумулятор|батарея|камера)\s+(?:(?:тоже|точно)\s+)?"
    r"(?:(?:не\s+)?меняли|родн\w*|замен[её]н\w*)\b|"
    r"родн\w*\s+(?:экран|стекло|дисплей)\b|без\s+(?:ремонт\w*|царапин\w*)\b|"
    r"не\s+вскрывал\w*|состояние\s+идеал\w*|\bв идеале\b|"
    r"(?:разбит\w*\s+задн\w*\s+крышк\w*|задн\w*\s+крышк\w*\s+(?:(?:не\s+)?разбит\w*|целая)|"
    r"пятн\w*\s+на\s+(?:экране|дисплее)|(?:экран|дисплей)\s+(?:без|с)\s+пятн\w*))", re.I,
)
_ESTIMATE_FOLLOWUP = re.compile(r"(?:(?:а|ну|и|тогда|за|него|мой|примерно|сколько|в|итоге|какая)\s+)*"
                                r"(?:дадите|даете|оценка|оцените)(?:\s+(?:примерно|за него|за мой))?"
                                r"|(?:а )?(?:по ?чем|за сколько) (?:возьмете|выкупите)"
                                r"|на какую оценку (?:можно )?рассчитывать|(?:приблизительная |предварительная )?оценка та же")
_TRADE_DIFFERENCE = re.compile(r"\b(?:(?:сколько|скок[ао]?)\s+(?:будет\s+)?доплат\w*|доплат\w*\s+с моим)\b", re.I)
_OWN_CAPACITY = re.compile(r"(?:а\s+)?мой\s+(?:на\s+)?(?P<size>\d+(?:\s*(?:гб|тб|gb|tb))?)"
                           r"(?:[, ]+(?:а\s+)?не\s+\d+(?:\s*(?:гб|тб|gb|tb))?)?[.?!]*", re.I)
_DEVICE_MEMORY = re.compile(r"\bу (?:(?P<own>моего|сдаваемого|старого) )?(?P<family>\w+) "
                            r"(?:на )?(?P<size>64|128|256|512|1024)\b", re.I)
_OWN_DEVICE = re.compile(r"\b(?:у меня|мой|моя|мо[её]|свой|могу сдать)\b", re.IGNORECASE)
_OFFER_DEVICE = re.compile(r"\b(?:сдать|сдам|сдаю|отдаю|отдам|примете|выкуп\w*|сколько\s+дадите)\b", re.IGNORECASE)
_ACCEPT_DEVICE = re.compile(r"\b(?:примете|принимаете|возьм[её]те)\b", re.I)
_BUY_DEVICE = re.compile(r"\b(?:купить|куплю|покупаю|беру|заберу)\b", re.IGNORECASE)
_NO_TRADE_DEVICE = re.compile(
    r"\b(?:не (?:хочу|буду|планирую) сда(?:ть|вать)|сдавать не буду|не сда(?:ю|м)|"
    r"передумал[аи]?\s+(?:свой\s+)?сдавать|(?:давай(?:те)?|беру|оформляйте)\s+без\s+(?:обмена|трейд[\s-]*ин\w*|trade[\s-]*in)|"
    r"(?:никакой\s+)?(?:трейд[\s-]*ин\w*|trade[\s-]*in|обмен)\s+не\s+нужен|сам[аи]?\s+буду\s+продавать\s+свой|"
    r"(?<!не )остав(?:лю|ляю)\s+(?:(?:свой|мой|старый)\s+)?(?:айфон\w*|iphone|телефон\w*)\b[^.,!?;\n]{0,20}\bсебе|"
    r"(?:свой|старый|мой)\s+(?:(?:айфон\w*|iphone|телефон\w*)\b[^.,!?;\n]{0,25})?\b(?<!не )остав(?:лю|ляю) (?:себе|дома))\b", re.I,
)
_UNSUPPORTED_OFFER = re.compile(r"\b(?:пиксел\w*|google|pixel|хонор\w*|honor|xiaomi|redmi|poco|"
                                r"айпад\w*|ipad|макбук\w*|macbook|huawei)\b", re.I)
_REPLACES_DEVICE = re.compile(r"\b(?:вместо (?:него|не[её]|моего)|друг(?:ой|ую)\s+(?:такой же|телефон|айфон|iphone))\b", re.I)
_KEEP_ITEM = re.compile(
    r"(?:нет )?(?:я |мне )?(?:(?:хочу|нужен|нужна|надо) )?(?:только|именно) "
    r"(?:этот|эту|это)(?: вариант| модель| товар)?(?: из объявления)?(?: хочу| нужен| нужна)?"
)
_PRODUCT_CATEGORY = re.compile(r"\b(?:планшет\w*|смартфон\w*|ноутбук\w*|наушник\w*|пылесос\w*|приставк\w*)\b", re.IGNORECASE)
_PHYSICAL_CARD_SIM = r"с\s+(?:физ\.?|физическ(?:ой|ою))\s+карт(?:ой|ою)"
_PHYSICAL_SIM = re.compile(r"\b(?:(?:физическ|обычн)\w*\s+(?:sim|сим(?:ку|ка)?)(?:[- ]карт\w*)?|"
                           rf"{_PHYSICAL_CARD_SIM}|"
                           r"симк\w*\s+(?:физическ|обычн)\w*|с\s+(?:sim|сим|симкой|сим[- ]?картой)|"
                           r"(?:sim|сим)(?=\s+(?:есть\b|бывает\b|имеется\b|(?:на\s+)?\d{2,4}\b)))\b", re.I)
_BOTH_SIM = re.compile(rf"(?:{_PHYSICAL_SIM.pattern})\s*(?:и|\+|плюс)\s*{_ESIM_WORD}\b|"
                       rf"\b{_ESIM_WORD}\s*(?:и|\+|плюс)\s*(?:{_PHYSICAL_SIM.pattern})", re.I)
_ORDINAL_OPTION = re.compile(
    r"(?:а |и )?(?:(?:у|на|за) )?(перв\w+|втор\w+|трет\w+|четверт\w+|[1-4])"
    r"(?: вариант\w*)?(?: сколько(?: стоит)?| по чем| цена)?$"
)
_SUPPLEMENT_CLAUSE = re.compile(
    r"(?<=[.!?;])\s+|\n+|,\s*(?=(?:(?:а|и|по)\s+)*(?:гарант|достав|самовывоз|цена|стоимост|ценник))",
    re.IGNORECASE,
)
_SERVICE_FEE = re.compile(r"\b(?:достав\w*|предоплат\w*|пвз|сдэк|курьер\w*)\b", re.IGNORECASE)
_PRICE_CLAUSE = re.compile(r"\b(?:цен[аыуеой]*|ценник\w*|стоимост\w*|прайс\w*|по\s*ч[её]м)\b", re.IGNORECASE)
_STOCK_DENIAL = re.compile(
    r"\b(?:(?:нет|не вижу|отсутствует)\b[^.!?;]{0,50}\bв наличии|"
    r"в наличии\s+(?:нет|не вижу)|не\s+в\s+наличии)\b",
    re.IGNORECASE,
)
_VARIANT_FILLER = re.compile(
    r"\b(?:а|и|да не|да|мне|вам|у|вас|нужен|нужна|нужно|нужны|надо|хочу|хотел|хотела|"
    r"бы|можно|есть|имеется|бывает|в наличии|в|на|цвет|цвете|цвета|вариант|памяти|только|пожалуйста|подскажите|"
    r"наверное|наверно|пожалуй|лучше|думаю|взять|давайте|скорее всего|все таки|тогда|обратно|"
    r"ой|тот же|такой же|та же|но|тоже|что показать|что посмотреть|главное|именно|супер|давай|че|верси[яюией]+)\b"
)
_AVAILABILITY_TURN = re.compile(
    r"(?:(?:а|подскажите|пожалуйста) )*"
    r"(?:(?:все )?(?:еще )?(?:в наличии|продается|продаете)|(?:еще )?есть(?: в наличии)?|наличие|"
    r"товар еще есть|актуально|(?:забрали уже или )?в силе|то что на фото осталось)"
)
_COLOR_TURN = re.compile(r"(?:(?:а|подскажите|пожалуйста) )*(?:какие цвета(?: есть| в наличии)?|в каких цветах(?: есть)?)")
_TRANSFER = re.compile(r"\b(?:перевод\w*|перевести|переведу|безнал\w*|реквизит\w*|бик|(?:расч[её]тн\w*|номер)\s+сч[её]т\w*)\b", re.IGNORECASE)
_TRANSFER_DETAILS = re.compile(
    r"\b(?:реквизит\w*|бик|номер\s+сч[её]т\w*|банк\s+получател\w*|расч[её]тн\w*\s+сч[её]т\w*|"
    r"юрлиц\w*|юридическ\w*\s+лиц\w*)\b", re.I,
)
_CONTACTLESS_CARD = r"(?:через\s+(?:банковский\s+)?терминал|на\s+терминале|терминалом|sber[ -]?pay|сбер[ -]?п[эе]й)"
_IN_STORE_QR = r"(?:qr|куар|кьюар)(?:[- ]?код\w*)?"
_CARD_CHANNEL = rf"(?:{_CONTACTLESS_CARD}|{_IN_STORE_QR}|(?:по\s+)?карте|картой)"
_CARD_CHANNEL_CHOICES = re.compile(rf"\b{_CARD_CHANNEL}(?:\s+или\s+(?:по\s+)?{_CARD_CHANNEL})+\b", re.I)
_CARD = re.compile(
    r"\b(?:(?:по|оплата)\s+(?:банковской\s+)?карт[еe]|(?:на|с) карт[еы]\b(?=[^.!?\n]{0,36}\bспиш\w*)|"
    r"сколько\s+(?:будет\s+)?с\s+(?:банковской\s+)?карты(?!\s+памяти)|"
    r"с\s+(?:банковской\s+)?карты(?!\s+памяти)\s+(?:тогда\s+)?сколько|"
    r"(?:спишут|спишется|снимут)\s+с\s+(?:банковской\s+)?карты|"
    r"на карточку (?=цен\w*|сколько)|(?:приложу|приложить|приложим)\s+(?:банковскую\s+)?карт(?:у|очку)(?!\s+памяти)|"
    rf"нал(?:ичные|ом)?\s*[/+]\s*карта|банковская\s+карта|картой|{_CONTACTLESS_CARD}|{_IN_STORE_QR})\b", re.I,
)
_NOT_CARD_PAYMENT = re.compile(
    r"\b(?:(?:sim|сим)[- ]карт\w*|(?:на|по) карте (?:город\w*|москв\w*|местност\w*)|"
    rf"{_PHYSICAL_CARD_SIM}|"
    r"не\s+(?:приложу|буду\s+прикладывать)\s+(?:банковскую\s+)?карт(?:у|очку)|"
    r"(?:без\s+(?:оплаты\s+)?|не\s+)(?:по карте|картой|с карты)|"
    rf"(?:по карте|картой)\s+не (?:буду|хочу|надо|нужно)|(?:не|без)\s+{_CONTACTLESS_CARD})\b", re.I,
)
_CARD_FEE = re.compile(r"\b(?:наценк\w*|надбавк\w*|комисси\w*|процент\w*|дороже)\b|"
                       r"(?:\+|\bплюс)\s*\d+(?:[.,]\d+)?\s*%", re.I)
_FEE_INCLUDED = re.compile(r"\b(?:уже (?:с (?:наценк|надбавк|комисси)|включ)|"
                           r"(?:наценк\w*|надбавк\w*|комисси\w*) (?:уже )?(?:учтен|включен)|"
                           r"сверху (?:еще )?(?:прибав|добав|платить|доплач))", re.I)
_CARD_FOLLOWUP = re.compile(
    r"(?:(?:понял[аи]?|тогда|а|ну|если|мерси|спасибо|хорошо|и|все|же|можно|ли|оплатить|заплатить) )*"
    r"(?:(?:за |на )?(?:ту же(?: версию)?|тот же(?: вариант)?|те же|нее|него|них) )?"
    rf"(?:по карте|картой|{_CONTACTLESS_CARD}|{_IN_STORE_QR})(?: (?:можно|оплатить|заплатить|одним платежом))*"
)
_CASH_FOLLOWUP = re.compile(r"(?:(?:а|ну|тогда|если|за)\s+)*(?:нал|налом|наликом|наличными|наличку|наличкой)")
_PAYMENT_CATEGORY = {
    "headphones": r"наушник(?:и|ов|ам|ами|ах)?",
    "computer": r"(?:мак(?:а|у|ом|е)?|ноутбук(?:а|у|ом|е)?)",
    "smartphone": r"(?:телефон|смартфон)(?:а|у|ом|е)?",
    "tablet": r"планшет(?:а|у|ом|е)?",
    "console": r"(?:приставк(?:а|у|е|ой|и)|консол(?:ь|и|ью))",
    "vacuum": r"пылесос(?:а|у|ом|е)?",
    "haircare": r"(?:фен|стайлер)(?:а|у|ом|е)?",
}
_PAYMENT_QUERY_WORDS = frozenset(
    "а и по у на эти за этот эта сколько стоят стоит будет будут выйдет выйдут обойдутся обойдется "
    "получится цена почем картой карте нал налом наликом наличными наличку qr куар тогда если мне подскажите пожалуйста "
    "именно верно правильно ровно итого подтвердите подтверди то есть все таки только "
    "сам сами саму само него нее них платить оплатить перевести переведу переводом".split()
)
_CASH_OR_EXCHANGE = re.compile(
    r"(?:а |то есть )?(?:это )?(?:нал|налом|наликом|наличными)(?: или (?:за сдачу|с обменом|с трейд ином))?"
)
_CASH_BUDGET = re.compile(r"\b(?:до|не дороже|в пределах)\s+(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,8})\s*"
                          r"([кk]\b|тыс\w*|₽|руб\w*)", re.I)
_CHEAPEST = re.compile(r"\b(?:сам\w* (?:деш[её]в\w*|недорог\w*|бюджетн\w*)|минимальн\w* цен\w*)\b", re.I)
_REJECT_COLOR = re.compile(r"(?:только не|любой кроме|любой цвет кроме|кроме)\s+(.+)")
_CREDIT = re.compile(r"\bкредит(?:а|е|ом|у|ы)?\b", re.I)
_INSTALLMENTS = re.compile(r"\bрассрочк[аеуиой]*\b", re.I)
_MONTHLY_PAYMENT = re.compile(r"\b(?:в месяц|ежемесячн\w*|помесячно)\b", re.I)
_FINANCING_FILLER = re.compile(
    r"(?:а|и|или|я|мы|мне|нам|можно|ли|есть|хочу|купить|оформить|в|у|вас|какие|условия|по|на|"
    r"оплатить|оплата|возможн[аыо]|доступен|доступна|доступны|пожалуйста|комиссия|это|как|ну|одно|то|же|"
    r"тоже|банковский|интересует|именно|не|карту|если|выдаете|даете|предоставляете|оформляете)"
)
_QUOTE_AMOUNT_CUE = re.compile(
    r"\b(?:есть|верно|правильно|реально|ровно|стоит|отдадите|подтверди(?:те)?|подтверждаете|получается)\b", re.I,
)
_AMOUNT_CONFIRMATION_TAIL = re.compile(
    r"^[\s,–—-]*(?:(?:это\s+)?(?:окончательно|финал|итого)\b|да\s*\?)", re.I,
)
_REFERENCE_NUMBER_PREFIX = re.compile(
    r"(?:\b(?:номер(?:\s+(?:заказа|брони|заявки))?|код|артикул|индекс)|№)\s*[:№#-]?\s*$", re.I,
)
_CARD_PRICE_CHECK = re.compile(r"\b(?:на карте|с карты)\s+за\b", re.I)
_NOT_FINANCING = re.compile(r"\b(?:без|не(?: (?:в|нужен|нужна))?)\s+(?:кредит\w*|рассрочк\w*)\b", re.I)
_SUPPLEMENT = re.compile(
    r"\b(?:достав\w*|отправ\w*|брон\w*|отлож\w*|заброниру\w*|беру|"
    r"гарант\w*|где|адрес\w*|самовывоз\w*|скид\w*|уступ\w*)\b", re.IGNORECASE,
)
_IPHONE = re.compile(
    r"\b(?:(?:iphone|айфон\w*)\s*(?P<version>\d{2}(?:e|с)?|duo|дуо|air|эйр|se|x[rs]?)|(?P<duo>duo|дуо))"
    r"(?:(?:\s*)(?P<trim>pro\s*max|про\s*макс|pro|про|plus|плюс|max|макс|mini|мини|air|эйр|duo|дуо)|(?P<plus>\+))?"
    r"(?![\w+])", re.IGNORECASE,
)
_SHORT_IPHONE = re.compile(
    r"\b(?P<version>\d{2})\s*(?P<trim>pro\s*max|про\s*макс|pro|про|plus|плюс|mini|мини|air|эйр|duo|дуо)\b",
    re.I,
)
_SAME_COLOUR = re.compile(
    r"\b(?:в этом цвете|(?:в (?:этом|том|таком)|(?:этого|того|такого)|(?:этот|тот|такой)) же цвет(?:е|а)?|"
    r"цвет (?:тот же|такой же)|цвет (?:оставим|оставьте|оставь) прежни[йм])\b",
)
_PRODUCT_INTEREST = re.compile(
    r"\b(?:хочу|ищу|возьму|интересу\w*|нуж(?:ен|на|но|ны)|вариант\w*|есть|в наличии|что по|насч[её]т|и ещ[её])\b", re.I,
)
_NOT_SHOPPING = re.compile(
    r"\b(?:не\s+(?:хочу|интересу\w*|нуж(?:ен|на|но|ны))|"
    r"(?:как|хочу)\s+(?:настро\w*|обнов\w*|почини\w*|подключ\w*))\b", re.I,
)
_SHORT_PRODUCT_ASK = re.compile(
    r"(?:а\s+)?(?:playstation(?:\s+[1-9])?(?:\s+(?:slim|pro|digital|disk))*|"
    r"samsung|xbox|nintendo|cfi\s+\d{4}[a-z])"
)
_BOOKING_REQUEST = re.compile(r"\b(?:беру|заберу|заброниру\w*|брон\w*|отлож\w*|резерв\w*)\b", re.I)
_BARGAIN_TURN = re.compile(r"(?:(?:а|ну|если|я|сегодня|щас|сейчас|прямо|бы)\s+)*"
                           r"(?:торг(?:а)?(?: есть| нет| возможен)?|за\s+\d[\d ]*(?:[кk]|тыс\w*|руб\w*)?"
                           r"\s+(?:забрал[а]?|заберу|возьму|отдадите)(?: бы)?(?: пойдет)?)")
_SAMSUNG = re.compile(
    r"\b(?:(?:samsung|самсунг|galaxy|галакси)\s+)*(?P<version>[сsаa]\s*\d{2}[eе]?)"
    r"(?:(?:\s*)(?P<trim>ultra|ультр[ау]|plus|плюс|fe)|(?P<plus>\+))?(?![\w+])", re.IGNORECASE,
)
_SAMSUNG_RADIO = re.compile(r"\b([45]\s*g|lte)\b", re.IGNORECASE)
_TRIMS = {
    "про": "Pro", "промакс": "Pro Max", "promax": "Pro Max", "плюс": "Plus",
    "макс": "Max", "мини": "Mini", "эйр": "Air", "дуо": "Duo", "ультра": "Ultra", "ультру": "Ultra", "fe": "FE",
}
_OTHER_PRODUCT = re.compile(
    r"\b(?:iphone|айфон\w*|samsung|самсунг|galaxy|галакси|pixel|пиксел\w*|xiaomi|redmi|poco|"
    r"dyson|дайсон|(?:hs|ht)\d{2}|macbook|макбук\w*|mac (?:mini|studio)|imac|ipad|ipod|айпад\w*|airpods|apple watch|playstation|ps[345]|"
    r"cfi|xbox|nintendo|switch|steam deck|huawei|honor|nothing phone|gopro|dji)\b", re.IGNORECASE,
)
_TERABYTE = re.compile(r"\b(?:(1|2|4|8)\s*)?терабайт\w*\b", re.IGNORECASE)
_BARE_RAM = re.compile(r"(?<![\w/])(4|6|8|12|16|18|24)\s+(?=(?:128|256|512|1024)\b)")
_LABELLED_RAM = re.compile(
    r"\b(?:оперативн\w*\s+памят\w*|оперативк\w*|озу|ram)\s*(?:на\s+|[:—-]\s*)?"
    r"([1-9]\d{0,2})(?:\s*(?:гб|gb)\b)?\b(?![\d/]|\s*(?:тыс\w*|руб\w*|₽|%))", re.I,
)
_RAM_AND_STORAGE = re.compile(
    r"(?<![\w/])(?P<ram>4|6|8|12|16|18|24|32|36|48|64|96|128|192)\s*"
    r"(?:(?:гб|gb)\s*)?(?:(?:озу|ram|оператив\w*)\s*)?(?:и|плюс|\+)\s*"
    r"(?=(?:\d+\s*(?:[гт]б|[gt]b)|128|256|512|1024|2048|4096)\b)", re.I,
)
_SENT_PRICE = re.compile(
    r"^(?:Остаётся )?(?P<title>.+?)\s+—\s+(?P<retail>\d[\d\s]*)\s*₽(?:\s+наличными)?(?:\s+без trade-in)?"
    r"(?:\s+\((?:картой — (?P<card>[\d\s]+)|переводом — (?P<transfer>[\d\s]+))₽\))?\.?\s*$"
)
_BUYER_VOICE = re.compile(
    r"^\s*(?:(?:[А-ЯЁ][а-яё-]+),\s*)?(?:(?:добрый (?:день|вечер)|доброе утро|здравствуйте|привет)[!.,\s]+)?"
    r"(?:подскажите(?:, пожалуйста)?,?\s+(?:есть ли|можно ли|сколько стоит|какая цена|"
    r"какие у вас|где вы|принимаете ли|вы\s+(?:принимаете|прода[её]те))|"
    r"(?:могу ли я|могу я|можно ли)\s+(?:(?:у вас|вам|к вам)\s+)?(?:оплатить|купить|приехать|перевести|сделать перевод)|"
    r"(?:хочу|хотел[аи] бы)\s+(?:у вас\s+)?(?:купить|узнать цену|заказать))\b", re.IGNORECASE,
)
_BASKET_CATEGORIES = {
    "computer": re.compile(r"\b(?:мак(?:а|е|ом|у)?|макбук\w*|macbook|ноутбук\w*)\b", re.I),
    "smartphone": re.compile(r"\b(?:айфон\w*|iphone|самсунг\w*|samsung|(?<!номер )телефон\w*|пиксел\w*|pixel)\b", re.I),
    "tablet": re.compile(r"\b(?:айпад\w*|ipad|планшет\w*)\b", re.I),
    "console": re.compile(r"\b(?:playstation|плейстейшн\w*|плойк\w*|ps5|приставк\w*)\b", re.I),
    "haircare": re.compile(r"\b(?:дайсон\w*|dyson|стайлер\w*|фен\w*)\b", re.I),
}
_BASKET_ACTION = re.compile(r"\b(?:оба|обе|подъед\w*|приед\w*|приехать|оформ\w*|брон\w*|заброниру\w*|"
                            r"отлож\w*|куп\w*|возьм\w*|поч[её]м|цен\w*)\b", re.I)
_BASKET_CONTEXT = re.compile(r"\b(?:оба|обе|обоих|обеих)\b", re.I)
_PICKUP_CONSENT = re.compile(r"\b(?:самовывоз\w*|подой\w*|подъед\w*|подъех\w*|прийт\w*|приед\w*|приех\w*|зай\w*|заберу)\b", re.I)
_DELIVERY_CHOICE = re.compile(r"\b(?:с доставкой|доставьте|курьером|отправьте|сдэк(?:ом|а)?|доставка)\b", re.I)
_FUTURE_PICKUP = re.compile(r"\b(?:завтра|послезавтра|в другой день)\b", re.I)
_SAME_DAY_RESERVE = re.compile(r"\bброн\w*\b[^.!?\n]{0,90}\bдень\s*[-–—]?\s*в\s*[-–—]?\s*день\b", re.I)


def basket_categories(ctx: ChatContext, pending: str, consent: bool) -> set[str]:
    if replaced := re.search(r"\bне\s+[^,.?!]{1,65}?,?\s+а\s+(.+)", pending, re.I):
        pending = replaced[1]
    categories = {category for category, pattern in _BASKET_CATEGORIES.items() if pattern.search(pending)}
    if len(categories) > 1 and _BASKET_ACTION.search(pending):
        return categories
    latest = next((message for author, message in reversed(ctx.history) if author in ("bot", "staff")), "")
    if not (_BASKET_CONTEXT.search(pending) or (consent and "для брони обоих" in normalize(latest))):
        return set()
    options = (ctx.quoted_subject or {}).get("options", [])
    categories = {option["category"] for option in options if option.get("category")}
    if len(categories) > 1:
        return categories
    categories = {category for category, pattern in _BASKET_CATEGORIES.items() if pattern.search(latest)}
    if len(categories) > 1:
        return categories
    if not _BASKET_CONTEXT.search(pending):
        return set()
    for i, (author, message) in reversed(list(enumerate(ctx.history[-16:]))):
        if author == "client" and re.search(r"\b(?:и ещ[её]|к нему|к ней|вместе с)\b", retail_part(message), re.I):
            window = ctx.history[-16:]
            previous = next((t for who, t in reversed(window[:i]) if who != "client"
                             and any(_SENT_PRICE.fullmatch(line) for line in t.splitlines())), "")
            pair = {cat for cat, pat in _BASKET_CATEGORIES.items()
                    if pat.search(retail_part(message)) or any(_SENT_PRICE.fullmatch(line) and pat.search(line)
                                                               for line in previous.splitlines())}
            return pair if len(pair) == 2 else set()
    return set()


def asks_for_both(pending: str) -> bool:
    return bool(_BASKET_CONTEXT.search(pending))


def basket_category_label(category: str) -> str:
    return {"computer": "ноутбука", "smartphone": "телефона", "tablet": "планшета", "console": "приставки",
            "haircare": "стайлера"}.get(category, "второго товара")


def basket_subjects(ctx: ChatContext, categories: set[str], palette: ImportColors | None) -> dict[str, ProductQuery | None]:
    subjects: dict[str, ProductQuery | None] = {}
    for author, text in reversed(ctx.history):
        if author not in ("bot", "staff"):
            continue
        alternatives: dict[str, dict[str, ProductQuery]] = {}
        for line in text.splitlines():
            match = _SENT_PRICE.fullmatch(line)
            query = listing_query(match["title"] if match else None, palette)
            if query and query.category in categories and query.category not in subjects:
                alternatives.setdefault(query.category, {})[query.model_dump_json()] = query
        for category, queries in alternatives.items():
            options = list(queries.values())
            first = options[0]
            if all(q.model == first.model and q.brand == first.brand for q in options):
                common = {k: v for k, v in first.attributes.items() if all(q.attributes.get(k) == v for q in options)}
                subjects[category] = first.model_copy(update={"attributes": common,
                    "required": [k for k in first.required if k in common]})
            else:
                subjects[category] = None
    listing = listing_query(ctx.item_title, palette)
    if listing and listing.category in categories:
        subjects.setdefault(listing.category, listing)
    return subjects


def pickup_plan(pending: str, history: list[tuple[str, str]]) -> str:
    for message in (pending, *(text for author, text in reversed(history[-12:]) if author == "client")):
        if _DELIVERY_CHOICE.search(message):
            return ""
        if _PICKUP_CONSENT.search(message):
            return message
    return ""


def requests_delivery(pending: str) -> bool:
    return bool(_DELIVERY_CHOICE.search(pending))


def reserve_on_day_of_pickup(plan: str, knowledge: str) -> bool:
    return bool(_FUTURE_PICKUP.search(plan) and _SAME_DAY_RESERVE.search(knowledge))


@dataclass
class QuoteRequest:
    queries: list[ProductQuery]
    payment: Literal["card", "transfer"] | None = None
    supplement: bool = False
    trade_in: bool = False
    has_separate_product: bool = False
    variant_choice: bool = False
    clarification: str | None = None
    confirmation: bool = False
    followup: str | None = None
    contextual_product: bool = False
    catalog_words: str | None = None
    introduction: str | None = None
    purchase_position: int | None = None


def asks_fixed_trade_value(text: str) -> bool:
    return bool(_REPLY_MONEY.search(text) and re.search(r"\b(?:дадите|возьм[её]те|оцените|выкупите)\b", text, re.I)
                and not re.search(r"\b(?:скидк\w*|сдач[ауи])\b", text, re.I))


def asks_trade_price_effect(text: str) -> bool:
    return bool(describes_trade_condition(text) and re.search(
        r"\b(?:цен\w*|стоимост\w*)\s+(?:самой\s+)?(?:покупки|нового\s+телефона)\b", text, re.I))


def separate_trade_in(pending: str, history: list[tuple[str, str]] | None = None) -> tuple[str, str]:
    """Separate the buyer's old device without dropping the remaining purchase questions."""
    retail, trade = _explicit_trade_in(pending)
    if trade and _ESTIMATE_FOLLOWUP.fullmatch(normalize(retail)):
        return "", f"{trade}\n{retail}"
    if trade and _named_phone(trade)[0] and not _NO_TRADE_DEVICE.search(trade):
        history = [*(history or []), ("client", trade)]
    if history and (describes_trade_condition(retail) or _OWN_TRADE_DETAIL.search(retail) or _DEVICE_MEMORY.search(retail)
                    or _ESTIMATE_FOLLOWUP.fullmatch(normalize(retail)) or asks_fixed_trade_value(retail)
                    or trade_memory_answer(retail, history)):
        retail, followup = _split_trade_followup(retail, history)
        if followup:
            trade = "\n".join(filter(None, (trade, followup)))
    return retail, trade


def _explicit_trade_in(pending: str) -> tuple[str, str]:
    if not (_BARE_TRADE_IN.search(pending) or _EXCHANGE_CREDIT.search(pending) or _TRADE_IN_AMOUNT.search(pending)
            or _TRADE_TOPIC_START.match(pending) or _TRADE_CALLBACK.search(pending) or _NO_TRADE_DEVICE.search(pending)
            or _OFFER_DEVICE.search(pending) and _OWN_DEVICE.search(pending)):
        return pending, ""
    purchase, exchange = [], []
    for part in _TRADE_SEPARATOR.split(pending):
        part = part.strip()
        if not part:
            continue
        trade_topic = _TRADE_TOPIC_START.match(part) or _NO_TRADE_DEVICE.search(part) or (
            _EXCHANGE_CREDIT.search(pending) and _OWN_DEVICE.search(part)
            and _named_phone(part)[0] and describes_trade_condition(part) and not _BUY_DEVICE.search(part)
        ) or (
            exchange and _EXCHANGE_CREDIT.search(part)
            and re.match(r"(?:а\s+)?(?:его|ее|её|такой|этот)\b", part, re.I)
        ) or (
            _OWN_DEVICE.search(part) and (_BARE_TRADE_IN.search(part) or
                                          (_EXCHANGE_CREDIT.search(part) and mentions_product(part)))
            and not _RETAIL_QUESTION.search(part)
        ) or (
            _TRADE_CONTEXT.search(part) and (_OFFER_DEVICE.search(part) or re.search(r"\bза стар\w*\b", part, re.I))
            and _named_phone(part)[0]
        ) or (
            _OFFER_DEVICE.search(part) and _unknown_replacement(part)
        ) or (
            not _PRICE_WORD.search(part) and (
                (_OFFER_DEVICE.search(part) and _OWN_DEVICE.search(part))
                or (_ACCEPT_DEVICE.search(part) and _named_phone(part)[0])
                or (_TRADE_CALLBACK.search(part) and _TRADE_CONTEXT.search(part))
            )
        )
        (exchange if trade_topic else purchase).append(part)
    return ("\n".join(purchase), "\n".join(exchange)) if exchange else (pending, "")


_BUYER_SELECTION = re.compile(r"\b(?:я (?:же |уже |ведь )*(?:просил[аи]?|выбрал[аи]?|хотел[аи]?|хочу|"
                               r"писал[аи]?|говорил[аи]?)|мне (?:нужен|нужна|нужно|нужны))\b", re.I)
_SELLER_OFFER = re.compile(r"\b(?:показываете|предлагаете|считаете|называете|пишете)\b|"
                           r"\b(?:вы|мне)\b[^,.!?;]{0,60}\b(?:предложили|предлагали|показали|показывали|посчитали|назвали|написали)\b", re.I)


def retail_part(pending: str, history: list[tuple[str, str]] | None = None) -> str:
    purchase = separate_trade_in(pending, history)[0]
    if (_BUYER_SELECTION.search(purchase) and _SELLER_OFFER.search(purchase)
            and not re.search(r"\b(?:оба|обе|обоих|обеих|и то и другое)\b", purchase, re.I)):
        # In a correction the seller's earlier suggestion is not a second purchase.
        parts = re.split(r"(?<=[,.!?;])\s+|\n+|\s+(?=(?:а|но)\s+(?:вы|мне|я)\b)", purchase, flags=re.I)
        if any(_BUYER_SELECTION.search(p) and not _SELLER_OFFER.search(p) for p in parts):
            purchase = " ".join(p for p in parts if not _SELLER_OFFER.search(p) or _BUYER_SELECTION.search(p)
                                or (p.endswith("?") and not re.search(r"\b(?:опять|вместо|почему|снова)\b", p, re.I)))
    deferred = re.search(r"\b(?:потом|позже) верн[её]мся к [^.!?;\n]+?[,;.]\s*(?:но )?сейчас\s+", purchase, re.I)
    if deferred:
        purchase = purchase[deferred.end():]
    correction = re.search(r"\bне\s+([^,.?!;\n]{1,80}),?\s+а\s+(.+)", purchase, re.I)
    if correction and mentions_product(correction[1]) and mentions_product(correction[2]):
        purchase = purchase[:correction.start()] + correction[2]
    return re.sub(r"\bхачу\b", "хочу", purchase, flags=re.I)


def refers_to_listing(pending: str) -> bool:
    return bool(_LISTING_ITEM_REFERENCE.search(pending) or _AD_PRICE_REFERENCE.search(pending))


def purchase_segments(pending: str) -> list[str]:
    return [part.strip() for part in _ADD_PRODUCT.split(pending) if part.strip()]


def purchase_clauses(pending: str) -> list[str]:
    """Only fan out when the buyer actually names or points at separate products."""
    comparison = re.sub(r"\b(?:кажд\w*\s+(?:отдельно|по\s+отдельности)|(?:цен[ау]|сколько)\s+кажд\w*)\b",
                        " ", pending, flags=re.I)
    if not can_resolve_from_words(comparison) or not (
        asks_for_product_options(pending) or _PRICE_WORD.search(pending) or _HOW_MUCH.search(pending)
        or re.search(r"\b(?:взять|купить|возьму|заберу|беру|заброниру\w*)\b", pending, re.I)
    ):
        return []
    clauses = purchase_segments(pending)
    clauses = [f"PlayStation {part}" if re.match(r"^(?:slim|слим)\b", part, re.I)
               and console_edition(part) & {"digital", "disk"} else part for part in clauses]
    products = [part for part in clauses if mentions_product(part) or refers_to_listing(part)
                or _POINTS_AT_PRODUCT.search(part) or has_model_identifier(part)
                or _SHORT_IPHONE.search(part)]
    if len(products) == 2 and _AD_PRICE_REFERENCE.search(products[1]) and re.search(
        r"\b(?:вернуть|верн[её]мся|вернусь|возвращаемся)\b", products[0], re.I
    ) and not mentions_product(products[1]):
        return []
    return products if len(products) > 1 else []


def points_at_product(pending: str) -> bool:
    return bool(_POINTS_AT_PRODUCT.search(pending))


def _edition_reference(tokens: set[str], model_words: list[str]) -> bool:
    # A partial "Pro" cannot select a "Pro Max", even if they share a generation.
    trims = {"pro", "max", "mini", "ultra", "plus", "xl", "fe"}
    requested = tokens & trims
    return bool(requested and requested == set(model_words) & trims
                and not tokens - requested - _REFERENCE_FILLER - {"в", "вас"})


def refers_to_listing_family(pending: str, listing: ProductQuery) -> bool:
    brand = product_words(listing.brand or "")
    parts = product_words(listing.model or "").removeprefix(f"{brand} ").split()
    if not parts:
        return False
    # References to a category or family, even with capacity/colour in a different order,
    # can inherit the known model. Every remaining word must be accounted for.
    normalized = _reference_words(pending)
    normalized = re.sub(r"\b(?:для (?:этого|этой)|с (?:такой|той) же памятью)\b", " ", normalized)
    categories = set()
    for cat, pattern in _PAYMENT_CATEGORY.items():
        if cat == "computer" and brand != "apple" and re.search(r"\bмак(?:а|у|ом|е)?\b", normalized):
            return False
        if re.search(rf"\b{pattern}\b", normalized):
            categories.add(cat)
            normalized = re.sub(rf"\b{pattern}\b", " ", normalized)
    tokens = set(normalized.split())
    family_words = {brand, parts[0]} - {""}
    if _edition_reference(tokens, parts) and can_resolve_from_words(pending):
        return True
    if categories <= {listing.category} and (categories or tokens & family_words):
        if not (tokens - family_words - _REFERENCE_FILLER):
            return True
    category, label = _category_reference(pending)
    if category and category == listing.category:
        return not label.startswith("мак") or brand == "apple"
    wording = product_words(_CAPACITY.sub(" ", _memory_text(pending)))
    words = set(wording.split())
    if parts[0] not in words and (not brand or brand not in words):
        return False
    if set(_OTHER_PRODUCT.findall(wording)) - {brand, *parts}:
        return False
    if (re.search(r"\d", wording) or mentioned_brands(wording) - {brand}
            or (words & {"pro", "max", "ultra", "xl", "air", "mini", "slim", "digital", "disk", "plus",
                         "fold", "flip", "fe", "edge", "lite", "buds", "watch", "tab"}) - set(parts)
            or not can_resolve_from_words(pending)):
        return False
    family = "|".join(re.escape(token) for token in {brand, parts[0]} if token)
    topic = re.search(rf"\b(?:по|за|у|насчет) (?:{family})\b|"
                      rf"\b(?:{family}) (?:по карте|картой|наличными|за нал|по цене|почем|сколько)\b", wording)
    previous = _RETURN_TO_FAMILY.search(wording)
    if previous:
        family_words = previous["family"].split()
        return parts[:len(family_words)] == family_words
    return bool(_POINTS_AT_PRODUCT.search(pending) or len(wording.split()) <= 4
                or (topic and (_PRICE_WORD.search(pending) or _HOW_MUCH.search(pending) or asks_cash(pending))))


def _prior_offer_groups(ctx: ChatContext, palette: ImportColors | None, *, basket_first: bool = False):
    """Сначала точные параметры последнего поиска, затем показанные предложения по сообщениям."""
    subject = ctx.quoted_subject or {}
    basket = [ProductQuery.model_validate(option) for group in subject.get("basket", []) for option in group]
    if basket and basket_first:
        yield basket
    if subject.get("model"):
        yield [ProductQuery.model_validate(subject)]
    if options := subject.get("options"):
        yield [ProductQuery.model_validate(option) for option in options]
    if basket and not basket_first:
        yield basket
    for author, text in reversed(ctx.history):
        if author not in ("bot", "staff") or "₽" not in text:
            continue
        offered = [listing_query(row["title"].lstrip("• -"), palette) for line in text.splitlines()
                   if (row := _SENT_PRICE.fullmatch(line))]
        if known := [query for query in offered if query and query.brand]:
            yield known


_SELECTION_FILLER = frozenset((
    "а и ну еще я мне нам тоже также заодно плюс хочу берем беру возьму возьмем нужен нужна нужны "
    "добавь добавьте тогда давайте пожалуйста наверное тот та ту самый самую этот эта эту же"
).split())

_REFERENCE_FILLER = _PAYMENT_QUERY_WORDS | frozenset((
    "вообще моделька модельку модельки эта это тот ту мне подходит теперь вариант с есть вам цену "
    "гига гигабайт гигов гигами гиг назовите скажите сообщите цене честной скидок без всяких менеджеров "
    "версия только тогда такой такая такой-то хочу купить наличку сколько за какая как какой какой-то "
    "сейчас уже посчитайте посчитай если не все таки ну нужна нужен себя эту пожалуйста ладно но"
).split())


def _reference_words(text: str) -> str:
    words = _CAPACITY.sub(" ", _memory_text(text))
    for start, end, _ in reversed(color_spans(words)):
        words = words[:start] + " " + words[end:]
    return product_words(words)


def _selection_label(pending: str) -> str:
    selected = re.search(r"\bвыбранн(?:ый|ую|ые|ого)\s+([\w -]+)(?:[?!.,;]|$)", pending, re.I)
    if selected:
        return product_words(selected[1])
    words = [word for word in normalize(pending).split() if word not in _SELECTION_FILLER]
    if len(words) == 1 and words[0].isalpha() and len(words[0]) >= 3:
        return words[0]
    # A fragment like «Pro 3 ... сколько картой на них» must occur verbatim in an offered model.
    words = [word for word in product_words(pending).split()
             if word not in _SELECTION_FILLER | _PAYMENT_QUERY_WORDS | {"все", "таки", "них", "него", "нее"}]
    if len(words) == 2 and words[0] in {"pro", "air", "mini", "slim", "ultra", "max"} and words[1].isdigit():
        return " ".join(words)
    return ""


def _matches_offer_label(label: str, offer: ProductQuery) -> bool:
    brand = product_words(offer.brand or "")
    model = product_words(offer.model or "").removeprefix(brand + " ").split()
    if not model or (model[0] == "playstation" and not playstation_console(offer.model or "")):
        return False
    if " " in label:
        return " " + label + " " in " " + " ".join(model) + " "
    spellings = product_spellings(model[0]) | product_spellings(brand)
    if label in spellings or product_words(label) in spellings:
        return True
    # Resolve typos against already offered names only. Short codes and model numbers are never corrected.
    return len(label) >= 5 and any(
        name[:2] == label[:2] and name.isalpha() and abs(len(name) - len(label)) <= 2
        and SequenceMatcher(None, label, name).ratio() >= 0.85
        for name in spellings
    )


def _category_reference(pending: str, selection: str = "") -> tuple[str | None, str]:
    wording = selection or normalize(_REPLY_MONEY.sub(" ", asked_title(pending) or pending))
    for category, family in _PAYMENT_CATEGORY.items():
        name = re.search(rf"\b{family}\b", wording)
        if name and set(_reference_words(wording[:name.start()] + " " + wording[name.end():]).split()) <= _REFERENCE_FILLER:
            return category, name[0]
    return None, ""


def _family_offers(ctx: ChatContext, pending: str, palette: ImportColors | None, selection: str = "") -> list[ProductQuery]:
    category, label = _category_reference(pending, selection)
    if not category and not selection and (not (mentions_product(pending) or _RETURN_TO_FAMILY.search(product_words(pending)))
            or not can_resolve_from_words(pending)
            or re.search(r"\d", _CAPACITY.sub(" ", _memory_text(pending)))):
        return []
    adding = bool(selection and set(normalize(pending).split()) & {"еще", "тоже", "также", "заодно", "плюс"})
    for group in _prior_offer_groups(ctx, palette, basket_first=adding):
        if category:
            matches = [q for q in group if q.category == category
                       and (not label.startswith("мак") or product_words(q.brand or "") == "apple")
                       and not (category == "console" and product_words(q.model or "").startswith("playstation")
                                and not playstation_console(q.model or ""))]
        elif selection:
            matches = [q for q in group if _matches_offer_label(selection, q)]
        else:
            matches = [q for q in group if refers_to_listing_family(pending, q)]
        if not matches:
            continue
        first = matches[0]
        if any((product_words(q.brand or ""), q.category, model_key(q.model or "")) !=
               (product_words(first.brand or ""), first.category, model_key(first.model or "")) for q in matches):
            return matches
        common = {k: v for k, v in first.attributes.items() if all(q.attributes.get(k) == v for q in matches)}
        return [first.model_copy(update={"attributes": common, "required": [k for k in first.required if k in common],
                                         "reference": "conversation"})]
    return []


_SEPARATE_DRIVE = re.compile(r"\b(?:дисковод (?:отдельно|отдельный|почем|сколько стоит)|"
                             r"(?:сам|отдельный|отдельно|купить|нужен|почем|сколько стоит) дисковод)\b")
_WANTS_DRIVE = re.compile(r"\b(?:с (?:дисками|диском|дисководом)|без дисковода|не (?:digital|disk|disc))\b")


def _console_request(ctx: ChatContext, pending: str, listing: ProductQuery | None,
                     palette: ImportColors | None) -> QuoteRequest | None:
    wording = console_words(pending)
    feature = console_drive_question(pending)
    separate = _SEPARATE_DRIVE.search(wording)
    choice = next((part for part in re.split(r"[.!?;\n]", pending) if _WANTS_DRIVE.search(console_words(part))), "")
    preference = bool(choice)
    if not (separate or feature is not None or preference):
        return None
    if ((not separate and _DEPENDENT_PRODUCT.search(pending)) or mentioned_brands(pending) - {"sony"}
            or _BOOKING_REQUEST.search(choice or pending)):
        return None
    if re.search(r"\b(?:ноутбук\w*|компьютер\w*|пк|пкш\w*|ремонт\w*|замен\w*|слом\w*|почин\w*)\b", wording):
        return None
    explicit = "playstation" in wording.split()
    if explicit and (re.search(r"\bplaystation\s+(?!5\b)\d", wording) or "cfi" in wording.split()):
        return None
    editions = set(re.sub(r"\bне (?:pro|slim)\b", "", wording).split()) & {"pro", "slim"}
    candidates = []
    for group in chain(_prior_offer_groups(ctx, palette), ([listing] if listing else [],)):
        if not explicit and any(q.category == "console" and not playstation_console(q.model or "") for q in group):
            return None
        candidates = [q for q in group if playstation_console(q.model or "")]
        if candidates:
            break
    if not explicit and not candidates:
        return QuoteRequest([], clarification="Для какой модели вам нужен отдельный дисковод?") if separate else None
    if separate:
        return QuoteRequest([ProductQuery(brand="Sony", model="PlayStation 5 Дисковод")])
    recalls_edition = re.search(r"\b(?:просил[аи]?|выбрал[аи]?|верн[уе]сь|верн[её]мся|ту же|тот же)\b", choice, re.I)
    if recalls_edition and not editions and not explicit and candidates:
        editions = set.intersection(*(console_edition(q.model or "") for q in candidates)) & {"pro", "slim"}
    candidates = [q for q in candidates if editions.issubset(console_edition(q.model or ""))]
    # «Она с дисководом?» спрашивает о предложенной версии. «Хочу с дисками» выбирает другую.
    specific = bool(re.search(r"\b(?:она|он|эта|этот|нее|него|ней|нем|там|комплекте|читает)\b", console_words(choice or pending)))
    if re.search(r"\b(?:вариант|версия|версию) (?:без дисковода|с дисководом|с дисками)\b", wording):
        specific = False
    if feature is not None and candidates and (specific or not preference):
        return QuoteRequest([q.model_copy(update={"reference": "conversation"}) for q in candidates[:6]],
                            contextual_product=True)
    if preference and not (specific or re.search(r"\b(?:не (?:надо|хочу)|чем отлич\w*|сравн\w*)\b", console_words(choice))):
        edition = "digital" if "digital" in console_edition(wording) else "disk"
        qualifiers = " ".join(sorted({edition, *editions}))
        sizes = [str(size) + " ГБ" for _, size in _options(pending, "Sony", palette)[1]]
        payment = "transfer" if _TRANSFER.search(pending) else "card" if asks_card(pending) else None
        return QuoteRequest([], payment, catalog_words=" ".join([f"PlayStation 5 {qualifiers}", *sizes]))
    return None


def asks_availability(pending: str) -> bool:
    return bool(_AVAILABILITY_TURN.fullmatch(normalize(pending)) or re.search(
        r"\b(?:в\s+наличии\b|наличие\b|ещ[её]\s+есть\b|есть\s*\?|остал(?:ся|ась|ось|ись)\b)",
        retail_part(pending), re.I,
    ))


def bargaining(pending: str) -> bool:
    return any(_BARGAIN_TURN.fullmatch(normalize(part)) for part in re.split(r"[,;!?\n](?!\d)", pending))


_BUYER_SHADE = re.compile(
    r"\bя (?:же |уже |ведь )*(?:просил[аи]?|выбрал[аи]?|хотел[аи]?|хочу|писал[аи]?|говорил[аи]?) "
    r"(?:(?:именно|про|цвет) )*$", re.I)
_SELLER_SHADE = re.compile(
    r"\bвы (?:мне |опять |снова )*(?:предложили|предлагаете|посчитали|считаете|назвали|показали|пишете) "
    r"(?:(?:мне|опять|снова|про|цвет) )*$", re.I)


def chosen_color_after_correction(text: str, palette: ImportColors) -> str:
    """Exclude a seller's quoted finish only when the buyer separately identifies their own."""
    shades = palette.spans(text)
    if len(shades) != 2 or shades[0][2] == shades[1][2]:
        return text
    for i, (start, end, _) in enumerate(shades):
        other = shades[1 - i][0]
        if _SELLER_SHADE.search(text[:start]) and _BUYER_SHADE.search(text[:other]):
            return text[:start] + text[end:]
    return text


def can_resolve_from_words(pending: str) -> bool:
    # Comparing ways to pay at the terminal doesn't introduce a second product.
    words = _CARD_CHANNEL_CHOICES.sub("картой", pending)
    if asks_cash(pending) and asks_card(pending) and not mentions_product(pending):
        words = re.sub(r"\bили\b", " ", words, flags=re.I)
    return not (_DEPENDENT_PRODUCT.search(pending) or _COMPARISON.search(words))


def wants_previous_colour(text: str) -> bool:
    words = normalize(text)
    match = _SAME_COLOUR.search(words)
    return bool(match and not re.search(r"\bне\s+(?:хочу\s+)?$", words[:match.start()]))


def wants_cheapest(text: str) -> bool:
    match = _CHEAPEST.search(text)
    return bool(match and not re.search(r"\bне\s+$", text[:match.start()], re.I))


def cash_budget(purchase: str) -> int | None:
    budget = _CASH_BUDGET.search(purchase)
    if not budget or asks_card(purchase) or any(topic.search(purchase) for topic in (_CREDIT, _TRANSFER, _INSTALLMENTS)):
        return None
    value = int("".join(budget[1].split()))
    if budget[2].lower().startswith(("к", "k", "тыс")):
        value *= 1000
    return value if 0 < value <= 100_000_000 else None


def asks_for_product_options(pending: str) -> bool:
    personal_choice = (re.search(r"^\s*(?:а\s+)?мне\s+(?:вообще\s+)?", pending, re.I)
                       and mentions_product(pending) and has_model_identifier(pending))
    return bool((_PRODUCT_INTEREST.search(pending) or personal_choice or _SHORT_PRODUCT_ASK.fullmatch(product_words(pending)))
                and not _NOT_SHOPPING.search(pending)
                and not _BOOKING_REQUEST.search(pending) and can_resolve_from_words(pending))


def mentions_product(pending: str) -> bool:
    return bool(_OTHER_PRODUCT.search(product_words(pending)))


_ASKED_TITLE = re.compile(
    r"^(?:(?:а|и|ну|скажите|подскажите|пожалуйста|здравствуйте|привет)[, !]+)*"
    r"(?:сколько\s+(?:стоит|стоят)|(?:по\s*ч[её]м|цен[ау]|стоимость)(?:\s+(?:на|у))?)\s+(.+?)$",
    re.I,
)
_TITLE_PRICE_SUFFIX = re.compile(r"^(.+?)\s+(?:по\s*ч[её]м|сколько стоит|сколько стоят)\s*$", re.I)
_SHOPPING_TITLE = re.compile(
    r"\b(?:хочу|интересует|нужен|нужна|нужно|мне бы|давай)\s+(?:вообще\s+)?(.+?)"
    r"[,;.?!]+\s*(?:(?:а|он|она|какая|какой|итого|за)\s+)*(?:цен(?:а|ник)|по\s*ч[её]м|сколько)\b", re.I,
)
_CONVERSATIONAL_LEAD = re.compile(
    r"^(?:(?:спасибо(?: большое)?|благодарю|спс|мерси|понял[аи]?|ясно|ок(?:ей)?|доброго(?: дня| вечера| времени суток)?|"
    r"добрый (?:день|вечер)|доброе утро|привет(?:ствую)?|здравствуй(?:те)?|здарова|"
    r"ну|а|и|слушай(?:те)?|подскажите|пожалуйста)\b[\W_]+)+", re.I,
)
_TITLE_PAYMENT_SUFFIX = re.compile(
    r"(?:[ ,]+(?:без (?:обмена|трейд[ ‑–—-]*ин\w*|trade[ ‑–—-]*in)|"
    r"(?:за )?(?:наличными|наличные|наличкой|налом|нал)|по карте|картой|переводом))+$", re.I,
)


def asked_title(purchase: str) -> str:
    """Разделяем «сколько стоит [товар]» и короткий вопрос о предыдущей позиции."""
    text = _CONVERSATIONAL_LEAD.sub("", purchase.strip(" \n?!.,;"))
    if inline := _SHOPPING_TITLE.search(text):
        return _TITLE_PAYMENT_SUFFIX.sub("", inline[1].strip(" ,!?."))
    # A buyer's reason for asking, following the question mark, is not part of the product name.
    first, separator, rest = text.partition("?")
    match = _ASKED_TITLE.fullmatch(first) or _TITLE_PRICE_SUFFIX.fullmatch(first)
    if not match and separator:
        match = _ASKED_TITLE.fullmatch(rest.strip()) or _TITLE_PRICE_SUFFIX.fullmatch(rest.strip())
    return _TITLE_PAYMENT_SUFFIX.sub("", match[1].strip(" ,!?.")) if match else ""


def has_model_identifier(text: str) -> bool:
    words = product_words(_CAPACITY.sub(" ", _memory_text(text)))
    return bool(re.search(r"\b(?:[a-z]+\d+[a-z0-9]*|[a-z]{2,} \d{1,4}|imac|mac mini|mac studio|apple)\b", words))


def answers_product_question(ctx: ChatContext, purchase: str) -> bool:
    """A short catalog model is a selection after the seller asks for one."""
    if (len(purchase.split()) > 12 or _NOT_SHOPPING.search(purchase)
            or not has_model_identifier(purchase) or not can_resolve_from_words(purchase)):
        return False
    history = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    previous = next((text for who, text in reversed(history) if who != "client"), "")
    return any(re.search(r"\b(?:како[йея]|какую|какие|точн\w+)\b[^?.!]{0,95}"
                         r"\b(?:модел\w*|комплектац\w*|вариант\w*|товар\w*|устройств\w*)\b", question, re.I)
               for question in re.findall(r"[^.!?\n]+\?", previous))


def names_another_item(title: str, palette: ImportColors) -> bool:
    """Для неизвестного артикула тоже нельзя заимствовать цену текущего объявления."""
    if not title or refers_to_listing(title) or payment_only(title):
        return False
    words = _CAPACITY.sub(" ", _memory_text(_RETAIL_QUESTION.sub(" ", title)))
    for start, end, _ in reversed(palette.spans(words)):
        words = words[:start] + " " + words[end:]
    if cash_budget(title) or trade_in_amounts(title):
        return False
    words = set(product_words(_VARIANT_FILLER.sub(" ", words)).split())
    context = {"это", "он", "она", "они", "такой", "такая", "этот", "эта", "модель", "модели", "версия", "версии",
               "комплектация", "товар", "сейчас", "сегодня", "будет", "стоит", "выйдет", "обойдется", "сколько",
               "цена", "итого", "финальная", "окончательная", "актуальная", "актуальна", "актуальны",
               "действительна", "действует", "реальная", "прежняя", "осталась", "ли", "же",
               "его", "ее", "них", "моя", "ваш", "за", "по", "с", "без",
               "и", "или", "наличными", "налом", "нал", "картой", "карте", "обмена", "обменом", "трейд", "ин", "trade",
               "in", "рублей", "оплата", "оплате", "при", "если", "заберу", "вместе", "оба", "один", "из",
               "сим", "симки", "есим", "физической", "физические", "две", "sim", "esim", "gb", "tb", "гб", "тб",
               "1", "2", "4g", "5g", "wi", "fi", "wifi", "lte", "physical"}
    return bool(words - context - _REFERENCE_FILLER)


def query_from_words(subject: ProductQuery, text: str, import_colors: ImportColors | None = None) -> ProductQuery:
    attrs, sizes, _ = _options(text, subject.brand, import_colors)
    if len(sizes) == 1:
        attrs = _with_capacity(attrs, *sizes[0])
    return subject.model_copy(update={"attributes": attrs})


def _changed_model(subject: ProductQuery, text: str, palette: ImportColors | None) -> str | None:
    """Некоторые характеристики в загруженных прайсах входят в название модели."""
    model = subject.model or ""
    if subject.category not in {"accessory", "headphones", "watch"} or not model:
        return None
    for start, end, _ in reversed(palette.spans(text) if palette else color_spans(text)):
        text = text[:start] + " " + text[end:]
    words = product_words(text)
    if subject.category == "accessory" and re.search(r"\b\d+(?:/\d+)?w\b", model, re.I):
        choice = re.search(r"\b\d+w\b", words)
        if not choice:
            return None
        target = re.sub(r"\b\d+(?:/\d+)?w\b", choice[0], model, flags=re.I)
    elif subject.category == "headphones" and re.fullmatch(r"airpods \d+(?: anc)?", product_words(model)):
        choice = re.search(r"\b(без|с) (?:anc|шумодав\w*|(?:активн\w+ )?шумоподавлени\w*)\b", words)
        if not choice:
            return None
        target = re.sub(r"\s+anc$", "", model, flags=re.I) + (" ANC" if choice[1] == "с" else "")
    elif subject.category == "watch" and (watch := _WATCH_CASE.search(product_words(model))):
        choice = re.search(r"\b\d{2}\b", words)
        if not choice:
            return None
        target = watch[0].rsplit(" ", 1)[0] + " " + choice[0]
    else:
        return None
    remainder = words[:choice.start()] + " " + words[choice.end():]
    if set(remainder.split()) <= _REFERENCE_FILLER | {"что", "ватт", "в", "какую", "скоко", "размер", "размере",
                                                      "ага", "да", "дешманский"}:
        return target
    return None


_ANC = r"(?:anc|шумодав\w*|(?:активн\w+ )?шумоподавлени\w*)"
_ANC_QUESTION = re.compile(rf"(?:(?:а|и) )?(?:они|эти|эта версия|эта модель) (?:идут )?с {_ANC}")
_ANC_PROMPT = re.compile(rf"\b(?:нуж\w*|хотите|интересует|подойдет)\b[^.!?\n]{{0,60}}\bс {_ANC}\s*\?")
_ANC_HEADPHONES = re.compile(rf"\b(?:airpods|наушник\w*)\b[^.!?]{{0,35}}\bс {_ANC}\b")


def _airpods_anc_choice(ctx: ChatContext, purchase: str, palette: ImportColors | None) -> QuoteRequest | None:
    words = product_words(purchase)
    named = re.search(rf"\bairpods (\d+) (?:верси\w+ )?с {_ANC}\b", words)
    named_headphones = _ANC_HEADPHONES.search(words) and not _NOT_SHOPPING.search(purchase)
    asks_about_current = bool(_ANC_QUESTION.fullmatch(words))
    confirms_anc = bool(re.fullmatch(rf"(?:да|ага|нужна|нужно|хочу)(?: (?:мне )?с {_ANC}| (?:нужна|хочу|именно))?", words))
    if not (asks_about_current or confirms_anc or named_headphones):
        return None
    subject, discussed = conversation_subject(ctx, palette)
    subject = subject if discussed else listing_query(ctx.item_title, palette)
    state = stored_purchase(ctx.quoted_subject)
    matches = []
    if state:
        matches = [(index, option) for index, item in enumerate(state.positions) for option in item.options
                   if len(item.options) == 1 and option.category == "headphones" and re.fullmatch(
                       rf"airpods {named[1] if named else r'\d+'}(?: anc)?", product_words(option.model or ""))]
    position = None
    if len(matches) == 1 and (named_headphones or confirms_anc or not subject or subject.category == "headphones"):
        position, subject = matches[0]
    payment = "transfer" if _TRANSFER.search(purchase) else "card" if asks_card(purchase) else None
    if named and named_headphones:
        query = ProductQuery(brand="Apple", category="headphones", model=f"AirPods {named[1]} ANC")
        return QuoteRequest([query], payment, variant_choice=True, contextual_product=True, purchase_position=position)
    if not subject or subject.category != "headphones":
        return None
    current = re.fullmatch(r"airpods (\d+)( anc)?", product_words(subject.model or ""))
    if not current:
        return None
    if confirms_anc:
        history = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
        previous = next((text for who, text in reversed(history) if who in {"bot", "staff"}), "")
        if not _ANC_PROMPT.search(previous.lower().replace("ё", "е")):
            return None
    target = subject if current[2] else subject.model_copy(update={"model": f"AirPods {current[1]} ANC", "model_id": None})
    lead = None
    if asks_about_current:
        lead = ("Да, у этой версии есть активное шумоподавление." if current[2]
                else f"У обычных AirPods {current[1]} активного шумоподавления нет. Оно есть у версии ANC.")
    return QuoteRequest([target], payment, variant_choice=True, contextual_product=True, introduction=lead,
                        purchase_position=position)


def _named_phone(text: str, *, iphone_context: bool = False) -> tuple[ProductQuery | None, str]:
    text = canonical_phone_order(text)
    text = re.sub(r"(?<![\w/])(?P<n>1[0-9])(?:-?(?:й|ый))?\s+(?:айфон(?:а|у)?|iphone)\b",
                  r"iPhone \g<n>", text, flags=re.I)
    patterns = [(_IPHONE, "Apple"), (_SAMSUNG, "Samsung")]
    matches = [(match, brand) for pattern, brand in patterns
               for match in pattern.finditer(text)]
    if not matches and not _OTHER_PRODUCT.search(text):
        matches = [(match, "Apple") for match in _SHORT_IPHONE.finditer(text)
                   if iphone_context or (11 <= int(match["version"]) <= 19
                                         and product_words(match["trim"]) in {"pro max", "promax"})]
    if len(matches) != 1:
        return None, text
    match, brand = matches[0]
    version = normalize(match["version"] or "duo").replace(" ", "")
    version = {"дуо": "duo", "эйр": "air"}.get(version, version)
    if brand == "Samsung":
        version = version.translate(str.maketrans("сае", "sae"))
    trim = normalize(match["trim"] or ("plus" if match.groupdict().get("plus") else "")).replace(" ", "")
    suffix = _TRIMS.get(trim, trim.title())
    model = f"{'iPhone' if brand == 'Apple' else 'Galaxy'} {version.title() if brand == 'Apple' else version.upper()}"
    if suffix:
        model += f" {suffix}"
    remainder = text[:match.start()] + " " + text[match.end():]
    if brand == "Samsung" and (radio := _SAMSUNG_RADIO.search(remainder)):
        model += f" {normalize(radio[1]).replace(' ', '').upper()}"
    return ProductQuery(brand=brand, category="smartphone", model=model), remainder


def _options(
    text: str, brand: str | None, import_colors: ImportColors | None = None,
) -> tuple[dict[str, Scalar], list[tuple[str | None, int]], set[str]]:
    memory = _memory_text(text)
    ram_sizes = set(_LABELLED_RAM.findall(memory))
    capacities = list(dict.fromkeys(_capacity(match) for match in _CAPACITY.finditer(_LABELLED_RAM.sub(" ", memory))))
    colors = set(import_colors.mentions(text) if import_colors else color_mentions(text))
    attrs: dict[str, Scalar] = {}
    if len(ram_sizes) == 1:
        attrs["ram_gb"] = int(next(iter(ram_sizes)))
    if len(colors) == 1:
        attrs["color"] = next(iter(colors))
    if _BOTH_SIM.search(text):
        attrs["sim"] = "physical_esim"
    elif sim := _reply_sim_label(("iPhone " if brand == "Apple" else "") + text):
        attrs["sim"] = attribute_value("sim", sim)
    elif _PHYSICAL_SIM.search(text):
        attrs["sim"] = "has_physical"
    if country := _line_country(text):
        attrs["region"] = attribute_value("region", country)
    if brand == "Samsung" and len(capacities) == 1 and not capacities[0][0] and (ram := _BARE_RAM.search(text)):
        capacities = [(ram[1], capacities[0][1])]
    return attrs, capacities, colors


_SPOKEN_STORAGE = {"шестьдесят четыре": 64, "сто двадцать восемь": 128,
                   "двести пятьдесят шесть": 256, "пятьсот двенадцать": 512, "пятсот двенадцать": 512}
_STORAGE_WORDS = re.compile(r"\b(?:" + "|".join(_SPOKEN_STORAGE) + r")\b(?!\s*(?:тысяч|рубл|процент|₽))", re.I)

_MEMORY_KIND = r"(?:оперативн\w* памят\w*|встроенн\w* памят\w*|памят\w*|накопител\w*|оперативк\w*|озу|ssd|ссд)"
_DOUBLE_MEMORY = re.compile(
    rf"\b(?:{_MEMORY_KIND}\s+)?(?:вдвое|в (?:два|2) раза)\s+(?:больше|меньше)(?:\s+{_MEMORY_KIND})?\b", re.I,
)
_MEMORY_CHOICE = "Вы имеете в виду оперативную память или объём накопителя?"
_MEMORY_CHOICE_REPLY = re.compile(rf"(?:(?:про|только) )?(?:{_MEMORY_KIND}|оперативн(?:ую|ой)|встроенн(?:ую|ой))")


def _memory_kind(words: str) -> str:
    if re.search(r"оператив|озу", words, re.I):
        return "ram_gb"
    if re.search(r"накопител|встроенн|ssd|ссд", words, re.I):
        return "storage_gb"
    return "memory"


def _relative_memory(text: str) -> tuple[str, bool] | None:
    match = _DOUBLE_MEMORY.search(text)
    if not match or not re.search(_MEMORY_KIND, match[0], re.I):
        return None
    if re.search(r"\b(?:чем|у моего|у моей)\b", text, re.I) or re.search(r"\bне\s*$", text[:match.start()], re.I):
        return None
    return _memory_kind(match[0]), "больше" in match[0].casefold()


def _memory_text(text: str) -> str:
    text = re.sub(r"(?<=\d)\s*(?:гигабайт\w*|гиг(?:а|ов|ами|ах|у)?)(?=\W|$)", " ГБ", text, flags=re.I)
    text = _STORAGE_WORDS.sub(lambda m: str(_SPOKEN_STORAGE[m[0].lower()]), text)
    text = _TERABYTE.sub(lambda m: f"{m[1] or '1'} ТБ", text)
    return _RAM_AND_STORAGE.sub(r"\g<ram>/", text)


def _with_capacity(attrs: dict[str, Scalar], ram: str | None, size: int) -> dict[str, Scalar]:
    return {**attrs, "storage_gb": size, **({"ram_gb": int(ram)} if ram else {})}


def trade_in_followup(history: list[tuple[str, str]]) -> bool:
    """Recognize a reply giving the old device after the store asked about an exchange."""
    for author, message in reversed(history[-10:]):
        if author == "client":
            if _withdraws_trade_offer(message):
                return False
            if _NO_TRADE_DEVICE.search(message):
                continue
            if retail_part(message) == message and not _TRADE_CONTEXT.search(message) and _PRICE_WORD.search(message):
                return False
            if _TRADE_CONTEXT.search(message) and not re.search(r"\bбез\s+(?:trade|трейд|обмена)", message, re.I):
                return True
        elif _TRADE_CONTEXT.search(message) and (
            _TRADE_DEVICE_REQUEST.search(message) or re.search(r"\bне\s+(?:можем\s+)?прин", message, re.I)
        ):
            return True
    return False


def _last_trade_offer(history: list[tuple[str, str]], *, iphone: bool = False) -> tuple[int, ProductQuery] | None:
    for index, (author, message) in reversed(list(enumerate(history))[-30:]):
        if author != "client":
            continue
        if _withdraws_trade_offer(message):
            return None
        if _NO_TRADE_DEVICE.search(message):
            continue
        _, trade = _explicit_trade_in(message)
        if trade or (_OWN_DEVICE.search(message) and not _BUY_DEVICE.search(message) and trade_in_followup(history[:index])):
            if (named := _named_phone(trade or message))[0]:
                if iphone and named[0].brand != "Apple":
                    return None
                return index, query_from_words(*named)
            if _unknown_replacement(trade):
                return None
            iphone = iphone or bool(re.search(r"\b(?:айфон\w*|iphone)\b", trade, re.I))
    return None


def _withdraws_trade_offer(text: str) -> bool:
    # A question about the price without an exchange doesn't withdraw an existing offer.
    return any(not re.search(r"\b(?:если|вдруг)\b[^.!?;\n]{0,80}$", text[:match.start()], re.I)
               for match in _NO_TRADE_DEVICE.finditer(text))


def _unknown_replacement(trade: str) -> bool:
    trade = re.split(r"\b(?:при покупке|в сч[её]т покупки|чтобы купить)\b", trade, maxsplit=1, flags=re.I)[0]
    if not trade or _named_phone(trade)[0]:
        return False
    return bool(_UNSUPPORTED_OFFER.search(trade) or re.search(
        r"\b(?:друг(?:ой|ую)\s+(?:телефон|модель|аппарат|айфон)|вместо (?:него|не[её])|"
        r"(?:сдам|сдаю|отдаю|сдать)\s+(?:свой\s+)?(?!iphone\b)[a-z][a-z\d-]+|"
        r"(?:сдам|сдаю|отдаю|сдать)\s+(?:свой\s+)?самсунг\w*)\b", trade, re.I,
    ))


def booking_needs_trade_quote(pending: str, history: list[tuple[str, str]]) -> bool:
    if re.search(r"\bбез\s+(?:trade[\s-]*in|трейд[\s-]*ин\w*|обмена)\b", pending, re.I) or _NO_TRADE_DEVICE.search(pending):
        return False
    return bool(asks_trade_in(pending) or _last_trade_offer(history))


def trade_memory_answer(pending: str, history: list[tuple[str, str]]) -> bool:
    if not re.fullmatch(r"(?:на\s+)?(?:128|256|512|1024)(?:\s*гб)?[.!?]?", pending.strip(), re.I):
        return False
    latest = next((text for author, text in reversed(history) if author in ("bot", "staff")), "")
    return bool(re.search(r"\b(?:памят\w*|гигабайт\w*)\b", latest, re.I)
                and re.search(r"(?:сдаваем|в вашем|у вашего|по .{0,24}трейд|для оценки напишите)", latest, re.I))


def _split_trade_followup(pending: str, history: list[tuple[str, str]]) -> tuple[str, str]:
    previous = _last_trade_offer(history)
    if not previous or _NO_TRADE_DEVICE.search(pending):
        return pending, ""
    if trade_memory_answer(pending, history):
        return "", pending
    _, device = previous
    remaining, details = [], []
    if correction := _DEVICE_MEMORY.search(pending):
        family = product_words(correction["family"])
        recent_prices = next((t for who, t in reversed(history) if who in ("bot", "staff") and quoted_prices(t)), "")
        offered_names = [m["title"] for line in recent_prices.splitlines() if (m := _SENT_PRICE.fullmatch(line))]
        own = correction["own"]
        if (family in product_words(device.model or "").split() or own and family in {"телефона", "телефон"}) and (
            own or not any(family in product_words(name).split() for name in offered_names)
        ):
            details.append(f"{correction['size']} ГБ")
            pending = pending[:correction.start()] + pending[correction.end():]
    for part in re.split(r"(?<=[?!.;])\s+|\n+|(?:,\s*|\s+и\s+)(?=(?:а\s+)?(?:у моего|насч[её]т \d{2}|по \d{2})\b)",
                         pending, flags=re.I):
        numbered = re.search(r"\b(?:насч[её]т|по|про)\s+(\d{2})\b", part, re.I)
        other_model = numbered and not re.search(rf"(?<!\d){numbered[1]}(?!\d)", device.model or "")
        named, _ = _named_phone(part)
        if named and (named.brand, named.model) != (device.brand, device.model):
            other_model = True
        clearly_old = _OWN_TRADE_DETAIL.search(part) or _OWN_DEVICE.search(part)
        detail = describes_trade_condition(part) or (clearly_old and _CAPACITY.search(part))
        standalone = not (mentions_product(part) or refers_to_listing(part) or
                          _PRICE_WORD.search(part) or _HOW_MUCH.search(part) or _PRODUCT_INTEREST.search(part))
        estimate = _ESTIMATE_FOLLOWUP.fullmatch(normalize(part)) or asks_fixed_trade_value(part)
        if not other_model and (estimate or (detail and (clearly_old or standalone or asks_trade_price_effect(part)))):
            details.append(part.strip())
        else:
            remaining.append(part.strip())
    return ("\n".join(filter(None, remaining)), "\n".join(filter(None, details))) if details else (pending, "")


def trade_in_phone(history: list[tuple[str, str]], pending: str) -> ProductQuery | None:
    _, trade = separate_trade_in(pending, history)
    separate = bool(trade)
    offer = trade or pending
    if _NO_TRADE_DEVICE.search(offer):
        return None
    if _unknown_replacement(trade):
        return None
    if (trade or contextual_trade_in(pending)) and not _named_phone(offer)[0]:
        previous = _last_trade_offer(history, iphone=bool(re.search(r"\b(?:айфон\w*|iphone)\b", trade, re.I)))
        if previous:
            index, phone = previous
            for offset, (who, text) in reversed(list(enumerate([*history[index + 1:], ("client", pending)], index + 1))):
                if who != "client":
                    continue
                if correction := _OWN_CAPACITY.fullmatch(text.strip()):
                    if size := _CAPACITY.fullmatch(correction["size"]):
                        return phone.model_copy(update={"attributes": _with_capacity(phone.attributes, *_capacity(size))})
                _, details = separate_trade_in(text, history[:offset])
                if details and (sizes := _options(details, phone.brand)[1]) and len(sizes) == 1:
                    return phone.model_copy(update={"attributes": _with_capacity(phone.attributes, *sizes[0])})
            return phone
    if not separate and (_PRICE_WORD.search(offer) or _HOW_MUCH.search(offer) or _BUY_DEVICE.search(offer)):
        if not (_OWN_DEVICE.search(offer) or _OFFER_DEVICE.search(offer)):
            return None
    if not separate and not (_TRADE_CONTEXT.search(offer) or _OFFER_DEVICE.search(offer)):
        if (_PRICE_WORD.search(offer) or _HOW_MUCH.search(offer) or _SUPPLEMENT.search(offer)
                or (asks_for_product_options(offer) and not _OWN_DEVICE.search(offer))
                or not trade_in_followup(history)):
            return None
    if re.search(r"\bбез\s+(?:trade|трейд|обмена)", offer, re.I) and not _OWN_DEVICE.search(offer):
        return None
    named, remainder = _named_phone(offer)
    if not named:
        return None
    phone = query_from_words(named, remainder)
    if "storage_gb" in phone.attributes:
        return phone
    for index, (author, message) in reversed(list(enumerate(history))[-30:]):
        if author != "client":
            continue
        if _withdraws_trade_offer(message):
            break
        if _NO_TRADE_DEVICE.search(message):
            continue
        _, old_trade = separate_trade_in(message)
        old = old_trade or message
        if not old_trade and not (_TRADE_CONTEXT.search(message) or _OWN_DEVICE.search(message)
                  or (not _PRICE_WORD.search(message) and trade_in_followup(history[:index]))):
            continue
        previous, remainder = _named_phone(old)
        if previous and previous.model != named.model:
            break
        if previous:
            prior = query_from_words(previous, remainder)
            if "storage_gb" in prior.attributes:
                return phone.model_copy(update={"attributes": {**prior.attributes, **phone.attributes}})
    return phone


def _trade_in_limits(policy: str, color: str | None = None) -> dict[tuple[str | None, str | None], int]:
    accepted = {}
    for line in policy.splitlines():
        parts = re.split(r"\s+[—–-]\s+|:\s+", line.lstrip(" \t•-·"), maxsplit=1)
        if len(parts) != 2 or not (amounts := trade_in_amounts(parts[1])):
            continue
        model, remainder = _named_phone(parts[0])
        if model and not normalize(remainder).strip():
            limit = max(amounts)
            for note in re.finditer(r"цвет\s+([^—–:()]+?)\s*[—–:-]\s*([^()]+)", parts[1], flags=re.I):
                if color and color_candidates(color) & color_candidates(note[1]) and (caps := trade_in_amounts(note[2])):
                    limit = min(limit, max(caps))
            accepted[(model.brand, model.model)] = limit
    return accepted


def trade_in_limit(phone: ProductQuery, policy: str) -> int | None:
    return _trade_in_limits(policy, str(phone.attributes.get("color") or "")).get((phone.brand, phone.model))


def trade_in_rejection(phone: ProductQuery | None, policy: str) -> str | None:
    if not phone or not phone.model:
        return None
    accepted = _trade_in_limits(policy)
    if not accepted or (phone.brand, phone.model) in accepted:
        return None
    size = phone.attributes.get("storage_gb")
    device = phone.model + (f" на {size // 1024} ТБ" if isinstance(size, int) and size % 1024 == 0
                           else f" на {size} ГБ" if isinstance(size, int) else "")
    return f"Понял, вы хотите сдать {device}. К сожалению, эту модель мы сейчас не принимаем по trade-in."


def _short_variant_choice(text: str, sizes: list[tuple[str | None, int]], colors: set[str],
                          import_colors: ImportColors | None) -> bool:
    without_sim = _PHYSICAL_SIM.sub(" ", _BOTH_SIM.sub(" ", text))
    without_sim = re.sub(rf"\b(?:с\s+)?{_ESIM_WORD}\b", " ", without_sim, flags=re.I)
    has_sim = without_sim != text
    if not (sizes or colors or has_sim):
        return False
    if len(colors) == 1:
        # Match the shopper's modifiers separately from the name of the finish.
        # A repeated inflected color in «если синего нет» still denotes one preference.
        wording = without_sim
        spans = import_colors.spans(wording) if import_colors else color_spans(wording)
        for start, end, _ in reversed(spans):
            wording = wording[:start] + " " + wording[end:]
        wording = normalize(_CAPACITY.sub(" ", _memory_text(wording)))
        wording = re.sub(r"\b(?:если(?: такого)? нет|друг(?:ой|ие) не предлагайте|"
                         r"(?:какой|какие) (?:есть )?(?:(?:самый|самые) )?(?:ближайш\w*|близк\w*|похож\w*)|"
                         r"если|строго|обязательно)\b", " ", wording)
        if not _VARIANT_FILLER.sub(" ", wording).strip():
            return True
    value = normalize(_CAPACITY.sub(" ", _memory_text(without_sim)))
    value = " ".join(_VARIANT_FILLER.sub(" ", value).split())
    if not value:
        return bool(sizes or has_sim)
    if sizes and set(_reference_words(text).split()) <= _REFERENCE_FILLER:
        return True
    return (import_colors.key(value) if import_colors else color_key(value)) in colors


def _configuration_offers(ctx: ChatContext, named: ProductQuery | None, text: str,
                          palette: ImportColors | None) -> list[ProductQuery]:
    """Use the selected items to resolve which product a short configuration modifies."""
    attrs, sizes, colors = _options(text, named.brand if named else None, palette)
    if not (sizes or attrs.get("sim")) or not _short_variant_choice(text, sizes, colors, palette):
        return []
    basket = (ctx.quoted_subject or {}).get("basket")
    groups = ([[ProductQuery.model_validate(option) for option in group] for group in basket]
              if basket is not None else [next(_prior_offer_groups(ctx, palette), [])])
    offers = []
    for group in groups:
        variants = {}
        for option in group:
            if not option.model or (named and not model_identity_matches(named, option)):
                continue
            if "sim" in attrs and option.category != "smartphone" and not (
                option.attributes.get("sim") or (option.category in {"tablet", "watch"}
                and re.search(r"\b(?:lte|cellular|5g)\b", product_words(option.model)))
            ):
                continue
            if sizes and option.category not in {"smartphone", "tablet", "computer", "console"} and not option.attributes.get("storage_gb"):
                continue
            key = (product_words(option.brand or ""), option.category, model_key(option.model))
            variants.setdefault(key, []).append(option)
        for matching in variants.values():
            first = matching[0]
            shared = {key: value for key, value in first.attributes.items()
                      if all(option.attributes.get(key) == value for option in matching)}
            offers.append(first.model_copy(update={"attributes": shared, "reference": "conversation",
                                                   "required": [key for key in first.required if key in shared]}))
    return offers


def conversation_subject(ctx: ChatContext, import_colors: ImportColors | None = None) -> tuple[ProductQuery | None, bool]:
    """Последний товар по уже отправленным предложениям и явным репликам покупателя."""
    if ctx.quoted_subject:
        if ctx.quoted_subject.get("model") or ctx.quoted_subject.get("model_id"):
            return ProductQuery.model_validate(ctx.quoted_subject), True
        state = stored_purchase(ctx.quoted_subject)
        if state and state.focus is not None and len(state.positions[state.focus].options) == 1:
            return state.positions[state.focus].options[0], True
        if ctx.quoted_subject.get("options"):
            return None, True
    history = list(ctx.history)
    while history and history[-1][0] == "client":
        history.pop()
    listing = listing_query(ctx.item_title, import_colors)
    selections: dict[str, Scalar] = {}
    for index, (author, message) in reversed(list(enumerate(history))):
        if author != "client":
            # A seller can repeat the offered phone and its estimate without changing the retail selection.
            previous_client = next((i for i in range(index - 1, -1, -1) if history[i][0] == "client"), None)
            if previous_client is not None:
                purchase, trade = separate_trade_in(history[previous_client][1], history[:previous_client])
                if trade and not purchase:
                    continue
            quoted = [listing_query(match["title"].lstrip("• -"), import_colors) for line in message.splitlines()
                      if (match := _SENT_PRICE.fullmatch(line))]
            quoted = [query for query in quoted if query and query.brand]
            if quoted:
                subject = quoted[0]
                if any(model_key(query.model or "", query.brand or "") !=
                       model_key(subject.model or "", subject.brand or "") for query in quoted):
                    return None, True
                common = {k: v for k, v in subject.attributes.items() if all(q.attributes.get(k) == v for q in quoted)}
                if "color" not in common and all(q.attributes.get("color") for q in quoted):
                    previous = next((text for who, text in reversed(history[:index]) if who == "client"), "")
                    requested = (import_colors.mentions if import_colors else color_mentions)(retail_part(previous))
                    if not requested and not _COLOR_TURN.fullmatch(normalize(previous)):
                        listing = listing_query(ctx.item_title, import_colors)
                        if listing and listing.attributes.get("color") and model_key(
                            listing.model or "", listing.brand or ""
                        ) == model_key(subject.model or "", subject.brand or ""):
                            requested = [str(listing.attributes["color"])]
                    if len(requested) == 1:
                        candidates = (import_colors.candidates if import_colors else color_candidates)(requested[0])
                        if all(q.attributes["color"] in candidates for q in quoted):
                            common["color"] = requested[0]
                return subject.model_copy(update={"attributes": {**common, **selections}, "reference": "conversation"}), True
        else:
            purchase = retail_part(message, history[:index])
            if not purchase:
                continue
            if purchase == message and (trade_in_phone(history[:index], message) or (
                _TRADE_IN_AMOUNT.search(message) and not _RETAIL_QUESTION.search(message)
            )):
                continue
            if listing and (refers_to_listing(purchase) or
                            (points_at_product(purchase) and refers_to_listing_family(purchase, listing))):
                return listing.model_copy(update={
                    "attributes": {**listing.attributes, **selections}, "reference": "conversation",
                }), True
            message = purchase
            if not mentions_product(message):
                attrs, sizes, colors = _options(message, listing.brand if listing else None, import_colors)
                if _short_variant_choice(message, sizes, colors, import_colors):
                    if len(sizes) == 1:
                        attrs = _with_capacity(attrs, *sizes[0])
                    for key, value in attrs.items():
                        selections.setdefault(key, value)
        named, remainder = _named_phone(message)
        if named:
            if (author != "client" and re.search(r"\b(?:оцен\w*|за ваш|после осмотра)\b", message, re.I)
                    and (offer := _last_trade_offer(history[:index])) and offer[1].model == named.model):
                continue
            attrs, sizes, _ = _options(remainder, named.brand, import_colors)
            if len(sizes) == 1:
                attrs = _with_capacity(attrs, *sizes[0])
            return named.model_copy(update={"attributes": {**attrs, **selections}, "reference": "conversation"}), True
        if author == "client" and mentions_product(message):
            return None, True
    if listing and selections:
        return listing.model_copy(update={"attributes": {**listing.attributes, **selections},
                                          "reference": "conversation"}), True
    return None, False


def carry_card_quote(ctx: ChatContext, quote: QuoteRequest, pending: str) -> bool:
    if not quote.variant_choice or quote.payment or not quote.queries or mentions_product(retail_part(pending)):
        return False
    history = list(ctx.history)
    while history and history[-1][0] == "client":
        history.pop()
    for author, message in reversed(history[-12:]):
        if author != "client":
            continue
        purchase = retail_part(message)
        if asks_card(purchase):
            return True
        if mentions_product(purchase) or _PRICE_WORD.search(purchase) or _RETAIL_QUESTION.search(purchase):
            return False
    return False


def quoted_subject(search: list[dict]) -> dict:
    """Храним выбранную комплектацию или однозначный запрос с обязательными условиями."""
    options = []
    seen = set()
    for result in search:
        query = result["query"]
        for match in result["matches"]:
            if not match.get("shown") or match["id"] in seen:
                continue
            seen.add(match["id"])
            attrs = {key: value for key, value in match["attributes"].items() if key != "few"}
            options.append({**query, "model": match["model"], "model_id": match["model_id"],
                            "attributes": attrs, "required": [key for key in query.get("required", []) if key in attrs],
                            "reference": "conversation"})
    context = {"options": options} if len(options) > 1 else {}
    exact = [(result["query"], match) for result in search for match in result["matches"] if match["relation"] == "exact"]
    if not exact:
        if options:
            context["options"] = options
        if len(search) == 1 and (search[0].get("storefront") or search[0]["status"] in ("same_model", "unavailable")
                                 or search[0]["query"].get("max_cash_price") or search[0]["query"].get("excluded_colors")):
            return {**context, **search[0]["query"], "reference": "conversation"}
        return context
    first_query, first_match = exact[0]
    if any(other.get("model_id") != first_match.get("model_id") for _, other in exact):
        if len(search) == 1 and first_query.get("model"):
            # Equivalent catalog aliases may have separate IDs (e.g. iPad with/without its year).
            return {**first_query, **context, "reference": "conversation"}
        return context
    shared = {key: value for key, value in first_match["attributes"].items()
              if key != "few" and all(other["attributes"].get(key) == value for _, other in exact)}
    if "region" not in first_query["attributes"]:
        shared.pop("region", None)
    requested_color = first_query["attributes"].get("color")
    if requested_color and "color" not in shared and all(
        query["attributes"].get("color") == requested_color for query, _ in exact
    ):
        shared["color"] = requested_color
    required = [key for key in first_query.get("required", []) if all(
        key in query.get("required", []) and query["attributes"].get(key) == first_query["attributes"].get(key)
        for query, _ in exact
    )]
    shared.update({key: first_query["attributes"][key] for key in required})
    return {**context, **first_query, "model": first_match.get("model") or first_query.get("model"),
            "attributes": shared, "required": required, "reference": "conversation",
            "model_id": first_match.get("model_id")}


def confirmed_variant_after_quote(subject: dict, later: list[tuple[str, str]]) -> dict:
    """Update a quoted configuration only from a later buyer choice acknowledged by the seller."""
    if not subject.get("model") or subject.get("options"):
        return subject
    for (who, selection), (seller, reply) in zip(later, later[1:]):
        if who != "client" or seller not in {"staff", "bot"} or not re.fullmatch(
            r"(?:да )?(?:(?:этот|данный|такой) (?:цвет|вариант) )?(?:есть(?: в наличии)?|в наличии)",
            normalize(reply),
        ):
            continue
        retail = retail_part(selection)
        colors = color_mentions(retail)
        if (not retail or not can_resolve_from_words(retail) or _OWN_DEVICE.search(retail)
                or _OFFER_DEVICE.search(retail) or len(colors) != 1):
            continue
        choice = price_request(ChatContext(quoted_subject=subject), retail)
        if not choice or len(choice.queries) != 1:
            continue
        chosen = choice.queries[0]
        brand = product_words(subject.get("brand") or "")
        if (model_key(chosen.model or "", brand) != model_key(subject["model"], brand)
                or chosen.attributes.get("color") != colors[0]):
            continue
        attrs = {**subject.get("attributes", {}), **chosen.attributes}
        if attrs == subject.get("attributes"):
            continue
        previous = subject
        subject = {**subject, "attributes": attrs, "excluded_colors": chosen.excluded_colors}
        if "basket" in previous:
            subject["basket"] = [
                [{**item, "attributes": attrs, "excluded_colors": chosen.excluded_colors}
                 if item.get("model") == previous["model"] and item.get("attributes", {}) == previous.get("attributes", {}) else item
                 for item in group] for group in previous["basket"]
            ]
    return subject


def _buyer_amounts(text: str) -> list[tuple[re.Match[str], int]]:
    """Buyer-supplied rubles, excluding product attributes like '16 256 ГБ'."""
    # Avito buyers also group thousands with a dot. Keep offsets in the original message.
    text = _DOTTED_RUBLES.sub(lambda m: m[0].replace(".", " "), text)
    offers = list(_ASKED_AMOUNT.finditer(text))
    amounts = [(m, int("".join(m["rubles"].split()))) for m in offers]
    for m in _REPLY_MONEY.finditer(text):
        if any(o.start() <= m.start() < o.end() for o in offers):
            continue
        if m["bare"] and _REFERENCE_NUMBER_PREFIX.search(text[:m.start()]):
            continue
        if m["bare"] and re.fullmatch(r"(?:[468]|12|16|24|32|48|64|96|128|192)\s+(?:128|256|512)", m["bare"]):
            continue
        # A generation immediately after a device family and its storage form a product reference.
        if (m["bare"] and re.fullmatch(r"\d{1,2}\s+(?:128|256|512)", m["bare"])
                and re.search(r"\b(?:iphone|айфон\w*|pixel|пиксел\w*|ipad|айпад\w*)\s*$", text[:m.start()], re.I)):
            continue
        amounts.append((m, _reply_amount(m)[0]))
    return [(m, v) for m, v in amounts if not re.match(r"\s*(?:[гт]б|[gt]b|м[аa]ч|ватт\w*|год\w*)\b", text[m.end():], re.I)]


def _amount_to_check(text: str) -> re.Match[str] | None:
    if _SERVICE_FEE.search(text) or _CASH_BUDGET.search(text):
        return None
    amounts = _buyer_amounts(text)
    if _QUOTE_AMOUNT_CUE.search(text) or ((asks_cash(text) or asks_card(text)) and "?" in text):
        return amounts[0][0] if amounts else None
    return next((match for match, _ in amounts if _AMOUNT_CONFIRMATION_TAIL.match(text[match.end():])), None)


def _macbook_configuration(ctx: ChatContext, purchase: str, palette: ImportColors | None) -> ProductQuery | None:
    """Resolve a short configuration after a MacBook question, before falling back to the listing."""
    if generation := re.fullmatch(r"(?:а |тогда )?([mм][1-9]\d*(?: (?:pro|max))?)", normalize(purchase)):
        prior, _ = conversation_subject(ctx, palette)
        if prior and (base := re.match(r"macbook (air|pro) (1[3-6])\b", product_words(prior.model or ""))):
            chip = generation[1].replace("м", "m").upper()
            return prior.model_copy(update={"model": f"MacBook {base[1].title()} {base[2]} {chip}", "model_id": None})
        return None
    wording = _CONVERSATIONAL_LEAD.sub("", purchase.strip(" \n.,?!"))
    wording = re.sub(r"^(?:(?:да|я|мне|хочу|купить|нужен|ищу|интересует)\s+)+", "", wording, flags=re.I)
    match = re.match(r"(?:(macbook|макбук|мак)\s+)?(air|эйр|эир|pro|про)\b"
                     r"(?:\s+(1[3-6])(?:\s*(?:дюйм\w*|inch|[″\"]))?(?=\s|$))?", wording, re.I)
    if not match:
        return None
    tail = wording[match.end():].strip()
    chip_pattern = re.compile(r"\b(?:(?:на|с|процессор\w*|чип\w*)\s+)?"
                              r"([mм][1-9]\d*(?:\s+(?:pro|про|max|макс))?)\b"
                              r"(?:\s+(?:процессор\w*|чип\w*))?", re.I)
    chips = list(chip_pattern.finditer(tail))
    if len(chips) > 1 or not (match[3] or chips):
        return None
    chip = product_words(chips[0][1]).upper() if chips else None
    if chip:
        tail = chip_pattern.sub(" ", tail).strip()
    tail = re.sub(r"(?:[, ]+(?:а )?)?(?:сколько стоит|поч[её]м|по ч[её]м)$", "", tail, flags=re.I).strip(" ,")
    extra, sizes, colors = _options(tail, "Apple", palette)
    if tail and not _short_variant_choice(tail, sizes, colors, palette):
        return None
    if not match[1]:
        history = ctx.history[:]
        while history and history[-1][0] == "client":
            history.pop()
        prior = next((line for who, text in reversed(history) if who == "client"
                      and ((line := retail_part(text)) and (
                          mentions_product(line) or re.search(r"\bмак\b", normalize(line))))), None)
        if prior is None:
            prior = ctx.item_title or ""
        if not re.search(r"\b(?:macbook|мак)\b", product_words(prior)):
            return None
    if len(sizes) > 1 or len(colors) > 1:
        return None
    if sizes:
        extra = _with_capacity(extra, *sizes[0])
    family = product_words(match[2]).title()
    name = " ".join(part for part in ("MacBook", family, match[3], chip) if part)
    return ProductQuery(brand="Apple", category="computer", model=name, attributes=extra)


def _mac_family_choice(ctx: ChatContext, purchase: str, palette: ImportColors | None) -> QuoteRequest | None:
    def partial_request(text: str) -> ProductQuery | None:
        match = re.fullmatch(r"(?:(?:да|а|я|хочу|нужен|нужна|ищу)\s+)*(?:мак|макбук|mac|macbook)\s+(.+)",
                             text.strip(" \t?!.,"), re.I)
        if match:
            # Parse only the shared chip and storage. The product line still needs the buyer's choice.
            query = _macbook_configuration(ChatContext(), f"MacBook Pro {match[1]}", palette)
            if query and query.attributes.get("storage_gb") and re.fullmatch(r"MacBook Pro M\d+", query.model or ""):
                return query
        return None

    question = "Какой Mac вам нужен — MacBook Air, MacBook Pro или настольный Mac?"
    if partial := partial_request(purchase):
        chip = partial.model.split()[-1]
        capacity = int(partial.attributes["storage_gb"])
        size = f"{capacity // 1024} ТБ" if capacity % 1024 == 0 else f"{capacity} ГБ"
        return QuoteRequest([], clarification=f"Понял, нужен Mac на {chip} с накопителем {size}. {question}")
    response = re.fullmatch(r"(?:да )?(air|эйр|эир|pro|про)|(?:че|что) такое|что случилось", normalize(purchase))
    if not response:
        return None
    history = ctx.spoken_history if ctx.spoken_history is not None else ctx.history
    for author, message in reversed(history[-12:]):
        if author != "client" or normalize(message) == normalize(purchase):
            continue
        if partial := partial_request(retail_part(message)):
            if not response[1]:
                return QuoteRequest([], clarification=question)
            family = product_words(response[1]).title()
            return QuoteRequest([partial.model_copy(update={"model": partial.model.replace("MacBook Pro", f"MacBook {family}")})],
                                contextual_product=True, variant_choice=True)
        if mentions_product(retail_part(message)):
            break
    return None


_NO_CELLULAR = re.compile(r"\b(?:без (?:lte|cellular|сим\w*|сотов\w*|мобильн\w*)|"
                          r"(?:lte|cellular|сотов\w*) не (?:беру|нуж\w*)|(?:только|просто) wifi)\b")
_WITH_CELLULAR = re.compile(
    r"\b(?:с (?:lte|cellular|сим\w*|сотов\w*|мобильн\w*)|(?:нуж\w*|хочу|беру|интересует) (?:lte|cellular))\b"
)
_WATCH_SIZE_REQUEST = re.compile(r"\b([3-5]\d)\s*(?:мм|mm)\b|"
                                 r"\b(?:размер\w*|корпус\w*|побольше|поменьше)[, ]+(?:на )?([3-5]\d)(?!\w)")
_WATCH_SERIES_REQUEST = re.compile(r"\b(?:series|сери[яию])\s+(\d{1,2})\b")
_IPAD_SCREEN_CHOICES = re.compile(r"\b(1[013]) (?:и|или) (1[013])\b")
_WIFI_SELECTION = re.compile(r"(?:(?:на|с|тогда|хочу|беру|нуж\w*|интересует)\s+)?wifi(?:\s+пожалуйста)?$")


def _apple_radio_and_case(ctx: ChatContext, purchase: str, palette: ImportColors | None) -> list[ProductQuery]:
    subject, discussed = conversation_subject(ctx, palette)
    subject = subject if discussed else listing_query(ctx.item_title, palette)
    if not subject or product_words(subject.brand or "") != "apple":
        return []
    if subject.category not in {"tablet", "watch"} or re.search(r"\b(?:ремонт\w*|как подключить|как настроить)\b", purchase, re.I):
        return []
    text = product_words(purchase)
    size_text = normalize(purchase)
    model = product_words(subject.model or "")
    families = set(_OTHER_PRODUCT.findall(text))
    no_cellular = _NO_CELLULAR.search(text) is not None
    wants_cellular = _WITH_CELLULAR.search(text) is not None
    if no_cellular and wants_cellular:
        return []

    if subject.category == "tablet" and model.startswith("ipad ") and not families:
        displays = _IPAD_SCREEN_CHOICES.search(text)
        wifi = _WIFI_SELECTION.fullmatch(text)
        if not (no_cellular or wants_cellular or displays or wifi) or not re.search(r"\b(?:wifi|cell|cellular|lte)\b", model):
            return []
        target = model
        if "wifi" in text or no_cellular or wants_cellular:
            target = re.sub(r"\b(?:wifi|cell|cellular|lte)\b", "Cellular" if wants_cellular else "Wi-Fi", target)
        targets = list(dict.fromkeys(re.sub(r"\b1[013]\b", size, target, count=1)
                                     for size in displays.groups())) if displays else [target]
    elif subject.category == "watch" and (case := _WATCH_CASE.search(model)) and families <= {"apple watch"}:
        if re.search(r"\b(?:тысяч\w*|рубл\w*)\b|₽", purchase, re.I):
            return []
        size = _WATCH_SIZE_REQUEST.search(size_text)
        series = _WATCH_SERIES_REQUEST.search(text)
        colors = palette.mentions(purchase) if palette else color_mentions(purchase)
        keep_case = colors and re.search(r"\b(?:размер|корпус)\b[^.!?]{0,15}\b(?:остав\w*|такой же|тот же)\b", text)
        if not (size or series or no_cellular or wants_cellular or keep_case):
            return []
        new_case = case[0]
        if size:
            new_case = new_case.rsplit(" ", 1)[0] + " " + (size[1] or size[2])
        if series:
            if " series " not in new_case:
                return []
            new_case = re.sub(r"\bseries \d+\b", f"series {series[1]}", new_case)
        tail = model[case.end():]
        if wants_cellular or no_cellular:
            tail = re.sub(r"\b(?:gps|lte|cellular)\b", " ", tail).strip()
            tail = " " + " ".join(filter(None, ("GPS Cellular" if wants_cellular else "GPS", tail)))
        targets = [model[:case.start()] + new_case.replace(" series ", " Series ") + " мм" + tail]
    else:
        return []

    attrs = {**subject.attributes, **query_from_words(subject, purchase, palette).attributes}
    attrs.pop("sim", None)
    choices = []
    for target in targets:
        changed = product_words(target) != model
        choices.append(subject.model_copy(update={"model": target if changed else subject.model,
                                                  "model_id": None if changed else subject.model_id,
                                                  "attributes": attrs,
                                                  "required": [key for key in subject.required if key in attrs],
                                                  "reference": "explicit" if changed else "conversation"}))
    return choices


def _keep_other_dimensions(ctx: ChatContext, purchase: str, palette: ImportColors | None) -> ProductQuery | None:
    """Apply explicitly named memory changes to the last variant, without reopening other dimensions."""
    change = re.search(
        rf"\b(?:ничего кроме (?P<kind>{_MEMORY_KIND})|остальн\w* (?:не (?:трога\w*|меня\w*)|остав\w*|без измен\w*))\b",
        purchase, re.I,
    )
    if mentions_product(purchase) or not change:
        return None
    subject, discussed = conversation_subject(ctx, palette)
    if not (subject and discussed):
        return None
    attrs = query_from_words(subject, purchase, palette).attributes
    dimension = _memory_kind(change["kind"] or "")
    dimensions = {"ram_gb", "storage_gb"} if dimension == "memory" else {dimension}
    updated = {key: value for key, value in attrs.items() if key in dimensions}
    if not updated:
        return None
    return subject.model_copy(update={"attributes": {**subject.attributes, **updated}, "reference": "conversation"})


def price_request(ctx: ChatContext, pending: str, import_colors: ImportColors | None = None, *,
                  product_options: bool = False) -> QuoteRequest | None:
    purchase = retail_part(pending)
    purchase = re.sub(r"^\s*не,\s+(?=(?:давай|тогда|лучше)\b)", "", purchase, flags=re.I)
    if re.match(r"^\s*или\s+", purchase, re.I):
        colors = import_colors.mentions(purchase) if import_colors else color_mentions(purchase)
        if len(colors) == 1:
            purchase = re.sub(r"^\s*или\s+", "", purchase, flags=re.I)
    if anc_choice := _airpods_anc_choice(ctx, purchase, import_colors):
        return anc_choice
    if family_choice := _mac_family_choice(ctx, purchase, import_colors):
        return family_choice
    configured = (_macbook_configuration(ctx, purchase, import_colors)
                  or _keep_other_dimensions(ctx, purchase, import_colors))
    choices = [configured] if configured else _apple_radio_and_case(ctx, purchase, import_colors)
    if choices:
        payment = "transfer" if _TRANSFER.search(purchase) else "card" if asks_card(purchase) else None
        return QuoteRequest(choices, payment, supplement=bool(_SUPPLEMENT.search(pending)),
                            variant_choice=True, contextual_product=True)
    if (_FEE_INCLUDED.search(normalize(purchase)) and not mentions_product(purchase)
            and not (_CREDIT.search(purchase) or _TRANSFER.search(purchase) or _SERVICE_FEE.search(purchase)
                     or _INSTALLMENTS.search(purchase))):
        previous = next((t for who, t in reversed(ctx.history) if who in ("bot", "staff")), "")
        if any((m := _SENT_PRICE.fullmatch(line)) and m["card"] for line in previous.splitlines()):
            purchase = "Это финальная цена картой?"
    if re.search(r"\b(?:диск|дисковод) отдельно (?:я )?не (?:просил[аи]?|нужен)\b", purchase, re.I):
        retained_console = re.split(r"[.!?;]", purchase.rstrip(".!?;"))[-1]
        if _category_reference(retained_console)[0] == "console":
            purchase = retained_console
    if asks_cash(purchase) and re.fullmatch(r"(?:это |а )*(?:с обменом|с трейд ином) или (?:это )?(?:за )?"
                                           r"(?:нал|наличные|наличными)(?: без (?:обмена|трейд ина))?", normalize(purchase)):
        purchase = "Это финальная цена наличными?"
    if _REPLY_MONEY.search(purchase) and _CASH_OR_EXCHANGE.fullmatch(normalize(_REPLY_MONEY.sub(" ", purchase))):
        purchase = "Это финальная цена наличными?"
    retained = re.search(r"\b(?:передумал[аи]?\s+(?:брать|покупать)|не\s+(?:беру|надо|нужно))\W+"
                         r"(?:мне\s+)?только\s+(телефон|приставк[ау]|ноутбук|планшет)\b", purchase, re.I)
    if retained:
        category = next((cat for cat, pattern in _BASKET_CATEGORIES.items() if pattern.fullmatch(retained[1])), None)
        if category and (query := basket_subjects(ctx, {category}, import_colors).get(category)):
            return QuoteRequest([query.model_copy(update={"reference": "conversation"})],
                                payment="card" if asks_card(purchase) else None, contextual_product=True)
    rejected_colors = []
    spans = import_colors.spans(purchase) if import_colors else color_spans(purchase)
    if len({shade for _, _, shade in spans}) > 1:
        # «Чёрный не хочу, нужен бордовый» contains two colors but only one selection.
        for start, end, shade in reversed(spans):
            rejection = re.match(r"\s+не (?:хочу|нужен|нужна|подходит|беру)\b[,; ]*", purchase[end:], re.I)
            if rejection:
                rejected_colors.append(shade)
                purchase = purchase[:start] + purchase[end + rejection.end():]
    # «Чёрный вместо синего» and «вместо синего хочу чёрный» select the same finish.
    if replacement := re.search(r"\bвместо\s+", purchase, re.I):
        spans = import_colors.spans(purchase) if import_colors else color_spans(purchase)
        rejected_finish = next((end for start, end, _ in spans if start == replacement.end()), None)
        if rejected_finish and len(spans) == 2:
            purchase = (purchase[:replacement.start()] + purchase[rejected_finish:]).strip()
    stated_offer = _amount_to_check(purchase)
    if stated_offer:
        # A buyer's quoted ruble amount is never a model number or a memory size.
        purchase = (purchase[:stated_offer.start()] + purchase[stated_offer.end():]).strip()
    narrowing = re.fullmatch(r".+\bне (?:надо|нужно|беру)[, ]+только\s+(.+)", purchase.strip(), re.I)
    if narrowing:
        purchase = f"нужен {narrowing[1]}"
    # Ignore the rejected capacity even when colour, payment or booking instructions follow it.
    purchase = re.sub(r"\bне\s+(?:на\s+)?(?:64|128|256|512|1024|2048|[1248]\s*(?:тб|tb))"
                      r"(?:\s*(?:гб|gb))?\s*[,;—-]?\s+а\s+(?=(?:на\s+)?\d)", "", purchase, flags=re.I)
    # In an explicit correction the rejected value must never become a search option.
    correction = re.fullmatch(r"(?:нет[, ]+)?не\s+(.+?)[, ]+а\s+(.+)", purchase.strip(), re.I)
    if correction:
        before, after = correction.groups()
        _, old_sizes, old_colors = _options(before, None, import_colors)
        _, new_sizes, new_colors = _options(after, None, import_colors)
        if ((old_sizes and new_sizes or old_colors and new_colors)
                and _short_variant_choice(before, old_sizes, old_colors, import_colors)
                and _short_variant_choice(after, new_sizes, new_colors, import_colors)):
            purchase = after
    subject, discussed = conversation_subject(ctx, import_colors)
    listing = listing_query(ctx.item_title, import_colors)
    reference = subject or listing
    if reference and (iphone := re.fullmatch(r"iphone (\d{2}) pro max", model_key(reference.model or ""))):
        wording = _reference_words(purchase)
        if (not re.search(r"\d", wording) and mentioned_brands(purchase) <= {"apple"}
                and re.search(r"\bобычн\w*\s+pro\b", wording)):
            purchase = re.sub(r"\bобычн\w*\s+(?:pro|про)\b", f"iPhone {iphone[1]} Pro", purchase, count=1, flags=re.I)
            purchase = re.sub(r"\bне\s+(?:max|макс)\b", "", purchase, flags=re.I)
    if not purchase_clauses(purchase) and (console := _console_request(ctx, purchase, listing, import_colors)):
        return console
    from_listing = refers_to_listing(purchase)
    selection = _selection_label(purchase)
    offers = [] if from_listing else _family_offers(ctx, purchase, import_colors, selection)
    if len(offers) > 1:
        models = list(dict.fromkeys(q.model for q in offers if q.model))
        question = "Какую версию хотите добавить" if selection else "Цену какой модели подсказать"
        return QuoteRequest([], clarification=f"{question} — {' или '.join(models[:4])}?")
    previous = offers[0] if offers else None
    if not (previous or from_listing) and subject and discussed and can_resolve_from_words(purchase):
        if _edition_reference(set(_reference_words(purchase).split()), product_words(subject.model or "").split()):
            previous = subject
    anchored_listing = listing if listing and (from_listing or not previous and refers_to_listing_family(purchase, listing)) else None
    named, remainder = _named_phone(
        purchase, iphone_context=any(
            reference and model_key(reference.model or "").startswith("iphone ") for reference in (subject, listing)
        ),
    )
    payment = "transfer" if _TRANSFER.search(purchase) else "card" if asks_card(purchase) else None
    configuration = (_configuration_offers(ctx, named, remainder, import_colors)
                     if not from_listing and (named or discussed) else [])
    if not named and subject and len([option for option in configuration if model_identity_matches(subject, option)]) == 1:
        # Prefer the current item when its features can answer the short follow-up.
        configuration = []
    if len(configuration) > 1:
        models = list(dict.fromkeys(option.model for option in configuration))
        question = (f"Для какой модели подобрать комплектацию — {' или '.join(models[:4])}?" if len(models) > 1
                    else f"Для какого из вариантов {models[0]} меняем комплектацию? Уточните, пожалуйста, цвет или версию.")
        return QuoteRequest([], payment, clarification=question)
    configured_offer = configuration[0] if configuration else None
    cash_limit = cash_budget(purchase)
    options = (ctx.quoted_subject or {}).get("options")
    console_options = [option for option in options or [] if option.get("category") == "console"]
    if selected := console_option(console_options, purchase):
        return QuoteRequest([selected], payment, variant_choice=True)
    if options and (ordinal := _ORDINAL_OPTION.fullmatch(normalize(purchase))):
        word = ordinal[1]
        number = int(word) if word.isdigit() else next(i for i, stem in enumerate(("перв", "втор", "трет", "четверт"), 1)
                                                       if word.startswith(stem))
        if number <= len(options):
            return QuoteRequest([ProductQuery.model_validate(options[number - 1])], payment)
        return QuoteRequest([], payment, clarification="Подскажите, пожалуйста, какой вариант из списка вы имеете в виду?")
    possible_price = _NON_PRODUCT_AMOUNT.sub(" ", purchase)
    stated_payment = bool(payment == "card" and trade_in_amounts(purchase) and re.search(
        r"\b(?:то есть|верно|правильно|итого|получается|ровно|подтверди(?:те)?)\b", purchase, re.I))
    confirmation = bool(_PRICE_CONFIRMATION.search(possible_price) or stated_payment or stated_offer)
    explicit = bool(confirmation or bargaining(purchase) or wants_cheapest(purchase)
                    or _PRICE_WORD.search(possible_price) or _HOW_MUCH.search(possible_price)
                    or (asks_cash(purchase) or payment) and mentions_product(purchase) and has_model_identifier(purchase))
    last_answer = next((message for author, message in reversed(ctx.history) if author in ("bot", "staff")), "")
    ram_reply = re.fullmatch(r"(?:тогда |на )?(4|6|8|12|16|18|24|32|36|48|64|96|128|192)(?: гб| gb)?", normalize(purchase))
    if ram_reply and subject and "сколько оперативной памяти вам нужно" in normalize(last_answer):
        query = subject.model_copy(update={"attributes": {**subject.attributes, "ram_gb": int(ram_reply[1])}})
        return QuoteRequest([query], payment, variant_choice=True)
    follow_up = bool(discussed and (ctx.quoted_subject or quoted_prices(last_answer))
                     and re.match(r"^\s*(?:а\s+|и\s+)?(?:на\s+)?[\w-]+", pending)
                     and (pending.strip().endswith("?") or re.match(r"^\s*а\s+", pending, re.IGNORECASE))
                     and not re.search(r"\b(?:наличи\w*|есть|остал\w*)\b", pending, re.IGNORECASE))
    requires_interpretation = not (anchored_listing or previous) and not _AVAILABILITY_TURN.fullmatch(normalize(purchase)) and ((
        named is None and (mentions_product(purchase) or _PRODUCT_CATEGORY.search(purchase))
    ) or not can_resolve_from_words(purchase))
    source = configured_offer or anchored_listing or named or previous or (subject if discussed else listing)
    changed_model = _changed_model(source, purchase, import_colors) if source and not named else None
    if changed_model:
        source = source.model_copy(update={"model": changed_model, "model_id": None})
    extra, capacities, colors = _options(remainder, source.brand if source else None, import_colors)
    same_colour = wants_previous_colour(purchase)
    # Repeating a family name to confirm a price doesn't reopen every variant of that family.
    confirmed_subject = False
    if (confirmation and named and discussed and subject and not from_listing and not options
            and not (extra or capacities or colors) and product_words(subject.brand or "") == product_words(named.brand or "")):
        brand = product_words(named.brand or "")
        if model_key(subject.model or "", brand) in _compatible_model_keys(model_key(named.model or "", brand), brand):
            source = subject
            confirmed_subject = True
    resize = _relative_memory(purchase) if not capacities and not requires_interpretation else None
    if _MEMORY_CHOICE in last_answer and not resize and _MEMORY_CHOICE_REPLY.fullmatch(normalize(purchase)):
        kind = _memory_kind(purchase)
        if kind != "memory":
            for who, turn in reversed(ctx.history):
                if who == "client" and (prior := _relative_memory(turn)):
                    resize = (kind, prior[1])
                    break
    if resize:
        kind, increase = resize
        if kind == "memory":
            if source and source.category == "computer":
                return QuoteRequest([], payment, clarification=_MEMORY_CHOICE)
            kind = "storage_gb"
        base = source.attributes.get(kind) if source else None
        if not isinstance(base, int) or base <= 0 or not increase and base % 2:
            question = "Сколько оперативной памяти вам нужно?" if kind == "ram_gb" else "Какой объём накопителя вам нужен?"
            return QuoteRequest([], payment, clarification=question)
        extra[kind] = base * 2 if increase else base // 2
    short_turn = normalize(purchase)
    if discussed and options and short_turn in {
        "этот или тот", "не понял какой именно", "не поняла какой именно", "это какой из них",
    }:
        return QuoteRequest([ProductQuery.model_validate(option) for option in options[:4]], payment)
    rejected = _REJECT_COLOR.fullmatch(short_turn)
    excluded = rejected_colors
    if rejected and colors and len(colors) == 1 and _short_variant_choice(rejected[1], [], colors, import_colors):
        excluded = sorted(colors)
        colors = set()
        extra.pop("color", None)
        requires_interpretation = False
    keep_item = bool(_KEEP_ITEM.fullmatch(short_turn))
    if keep_item:
        source = (subject if ctx.quoted_subject and "из объявления" not in short_turn else listing) or subject
    any_color = bool(re.search(r"\b(?:любой цвет|цвет любой|цвет неважен)\b", short_turn))
    color_menu = bool(_COLOR_TURN.fullmatch(short_turn) or any_color or excluded)
    variant_choice = bool(not named and not requires_interpretation and (
        keep_item or color_menu or resize or changed_model or _AVAILABILITY_TURN.fullmatch(short_turn)
        or ("ram_gb" in extra and source and source.category == "computer" and len(short_turn.split()) <= 5)
        or ("sim" in extra and _PHYSICAL_SIM.search(purchase) and
            all(word in {"не", "а", "только", "мне", "нужна"} for word in normalize(_PHYSICAL_SIM.sub("", purchase)).split()))
        or _short_variant_choice(purchase, capacities, colors, import_colors)
    )) or bool(named and (same_colour or asks_for_product_options(purchase) or not normalize(remainder)
                          or _short_variant_choice(remainder, capacities, colors, import_colors)))
    changed_options = bool(extra or capacities or colors)
    listing_request = bool(anchored_listing and (asks_for_product_options(purchase) or changed_options
                                                 or asks_cash(purchase) or asks_card(purchase)))
    wants_price = explicit or variant_choice or listing_request or product_options or cash_limit or _CASH_FOLLOWUP.fullmatch(short_turn) or (follow_up and changed_options) or (
        same_colour and (mentions_product(purchase) or has_model_identifier(purchase) or (source and len(capacities) == 1))
    ) or (
        selection and mentions_product(selection)
    ) or (
        previous and (selection or payment or asks_cash(purchase) or asks_for_product_options(purchase) or changed_options
                      or _category_reference(purchase)[0])
    ) or (
        payment == "card" and (_CARD_FOLLOWUP.fullmatch(short_turn) or _CREDIT.search(pending) or _INSTALLMENTS.search(pending))
    )
    trade_in = asks_trade_in(pending)
    if not wants_price or (_TRADE_IN_AMOUNT.search(purchase) and not _RETAIL_QUESTION.search(purchase)):
        return None

    supplement = bool(_SUPPLEMENT.search(pending))
    if not source and variant_choice and not requires_interpretation:
        return QuoteRequest([], payment, supplement, trade_in, variant_choice=True,
                            clarification="Подскажите, пожалуйста, какая модель вам нужна?")
    if not source or requires_interpretation or len(colors) > 1:
        return QuoteRequest([], payment, supplement, trade_in, not can_resolve_from_words(purchase),
                            confirmation=confirmation)
    attrs = dict(source.attributes)
    if (previous and source is previous and listing and listing.attributes.get("sim")
            and len({option.get("attributes", {}).get("sim") for option in options or []} - {None}) < 2
            and model_key(source.model or "", product_words(source.brand or "")) ==
                model_key(listing.model or "", product_words(listing.brand or ""))):
        attrs.setdefault("sim", listing.attributes["sim"])
    if color_menu:
        attrs.pop("color", None)
    if named:
        reference = subject if discussed else anchored_listing
        if reference and model_key(reference.model or "", reference.brand or "") == model_key(named.model or "", named.brand or ""):
            attrs.update({k: v for k, v in reference.attributes.items() if k in ("sim", "region")})
    elif (not discussed and colors and not capacities and not variant_choice and not anchored_listing
          and not attrs.get("color")):
        # A color-only question in an uncolored listing can cover all capacities.
        # A fully specified listing already establishes the variant being priced.
        attrs.pop("storage_gb", None)
        attrs.pop("ram_gb", None)
    attrs.update(extra)
    options = [_with_capacity(attrs, *capacity) for capacity in capacities] if capacities else [attrs]
    required = [key for key in source.required if all(key in option for option in options)]
    if re.search(r"\b(?:только|обязательно|строго|друг(?:ой|ие) не предлагайте)\b", pending, re.IGNORECASE):
        required.extend(key for key in extra if key not in required)
        required_size = any(_CAPACITY.search(clause) or _TERABYTE.search(clause) for clause in re.findall(
            r"\b(?:только|обязательно|строго)\b[^.!?\n;]*", pending, re.IGNORECASE))
        if capacities and required_size and "storage_gb" not in required:
            required.append("storage_gb")
    if keep_item:
        required = list(attrs)
    restrictions = {}
    if colors or color_menu:
        restrictions["excluded_colors"] = excluded
    if cash_limit is not None or bargaining(purchase):
        restrictions["max_cash_price"] = cash_limit
    queries = [source.model_copy(update={"attributes": attrs_, "required": required, **restrictions}) for attrs_ in options[:6]]
    return QuoteRequest(queries, payment, supplement, trade_in, variant_choice=variant_choice, confirmation=confirmation,
                        contextual_product=bool(configured_offer or changed_model or confirmed_subject or (named and same_colour)
                                                or (previous and source is previous) or anchored_listing))


def _card_total(price: int, markup: Decimal) -> int:
    return int((Decimal(price) * (1 + markup / 100)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _finish_label(official: str, localized: str | None) -> str:
    # The importer keeps multiple Russian aliases. A buyer needs one shade and its official name.
    if localized and "," in localized:
        return f"{localized.rsplit(',', 1)[1].strip()} ({official})"
    return localized or official


def _line(match: Match, card_markup: Decimal | None = None, *, payment_method: str = "картой",
          cash_label: str = "без trade-in") -> str:
    item = match.item
    name = item.name
    color = item.attributes.get("color")
    details = []
    if storage := item.attributes.get("storage"):
        if normalize(storage) not in normalize(name) and not ("/" in storage and normalize(storage.split("/")[-1]) in normalize(name)):
            size = item.attributes.get("catalog_attributes", {}).get("storage_gb")
            if not (isinstance(size, int) and size % 1024 == 0 and re.search(rf"\b{size // 1024}\s*(?:тб|tb)\b", name, re.I)):
                details.append(storage)
    if color:
        official, localized = color_label(color)
        display = _finish_label(official, localized)
        if localized and "," not in localized and len(color_candidates(localized)) > 1:
            display = f"{localized} ({official})"
        if localized:
            # Stored names can already contain both halves of a bilingual label.
            label = rf"\b{re.escape(official)}\b(?:\s*\(\s*{re.escape(localized)}\s*\))?|\b{re.escape(localized)}\b"
            name, replaced = re.subn(label, lambda _: display, name, count=1, flags=re.I)
            if not replaced:
                details.append(display)
        elif f" {normalize(official)} " not in f" {normalize(name)} ":
            details.append(official)
    if country := item.attributes.get("country"):
        details.append(country.upper() if country.casefold() in {"сша", "оаэ", "ес", "usa", "uk"} else country[:1].upper() + country[1:])
    if sim := item.attributes.get("sim"):
        details.append(sim)
    title = ", ".join([name, *details])
    line = f"{title} — {format_price(int(item.price))} ₽ {cash_label}"
    if card_markup is not None:
        card_total = _card_total(int(item.price), card_markup)
        line += f" ({payment_method} — {format_price(card_total)} ₽)"
    return line


def _shown_matches(result: SearchResult) -> list[Match]:
    exact = [match for match in result.matches if match.relation == "exact"]
    candidates = exact or result.matches
    if not exact:
        return [match for match in candidates if match.relation == "same_model"][:1]
    attributes = result.query.attributes
    sim_types = {m.item.attributes.get("sim") for m in exact} - {None}
    if "color" in attributes and "sim" not in attributes and len(sim_types) > 1:
        by_configuration = {}
        for match in exact:
            attrs = match.item.attributes
            key = attrs.get("storage"), attrs.get("sim"), attrs.get("color")
            by_configuration.setdefault(key, match)
        return list(by_configuration.values())[:6]
    storage = {m.item.attributes.get("storage") for m in exact}
    if "storage_gb" not in result.query.attributes and len(storage) > 1:
        first_by_variant = {}
        for match in exact:
            attrs = match.item.attributes
            key = attrs.get("storage"), attrs.get("color") if "color" in result.query.attributes else None
            first_by_variant.setdefault(key, match)
        candidates = list(first_by_variant.values())
    return candidates[:4]


def quote_trace(results: list[SearchResult], with_prices: bool) -> list[dict]:
    trace = []
    seen = set()
    for result in results:
        row = result.context()
        shown = {match.item.key: _line(match) for match in _shown_matches(result)} if with_prices else {}
        for match in row["matches"]:
            line = shown.get(match["id"])
            if line and line not in seen:
                match["shown"] = True
                seen.add(line)
        trace.append(row)
    return trace


def _variant_difference(key: str, difference: dict) -> str:
    label = {"storage_gb": "память", "ram_gb": "оперативная память", "color": "цвет", "sim": "тип SIM",
             "region": "регион", "kit": "комплектация"}.get(key, key.replace("_", " "))

    def display(value: Scalar) -> str:
        if key == "sim":
            return _SIM_LABEL.get(str(value), str(value))
        if key == "color":
            official, russian = color_label(str(value))
            return russian or official
        return f"{value} ГБ" if key in ("storage_gb", "ram_gb") else str(value)

    wanted = display(difference["requested"])
    if difference["found"] is None:
        return f"в прайсе нет данных по параметру «{label}» (вы запросили {wanted})"
    if key == "color":
        return f"вы выбрали цвет «{wanted}», в прайсе есть «{display(difference['found'])}»"
    return f"{label} — {display(difference['found'])} вместо {wanted}"


def _substitution_note(match: Match) -> str:
    changes = match.differences
    if set(changes) == {"color"}:
        wanted = color_label(str(changes["color"]["requested"]))
        if changes["color"]["found"] is None:
            return f"Цвет этого варианта не указан, поэтому подтвердить оттенок «{wanted[1] or wanted[0]}» пока не могу."
        found = color_label(str(changes["color"]["found"]))
        wanted_label, found_label = _finish_label(*wanted), _finish_label(*found)
        if wanted_label == found_label:
            # Different official finishes can share a Russian translation (e.g. Black / Jet Black).
            wanted_label, found_label = wanted[0], found[0]
        return (f"В цвете «{wanted_label}» у этой комплектации сейчас нет подтверждённой цены. "
                f"Могу предложить цвет «{found_label}».")
    if set(changes) == {"sim"} and changes["sim"]["found"] is None:
        return "Тип SIM у конкретного экземпляра нужно подтвердить. Цена по прайсу:"
    return "Ближайший вариант этой модели по прайсу: " + "; ".join(
        _variant_difference(key, difference) for key, difference in changes.items()) + "."


def format_quote(results: list[SearchResult], card_markup: Decimal | None = None, *, payment_method: str = "картой") -> str:
    if not results or all(r.status == "ambiguous" for r in results):
        return "Подскажите, пожалуйста, какую модель вы имеете в виду?"
    lines = []
    seen = set()
    for result in results:
        matches = _shown_matches(result)
        if not matches and (result.query.max_cash_price or result.query.excluded_colors):
            model = result.query.model or "этой модели"
            budget = f" до {format_price(result.query.max_cash_price)} ₽ наличными" if result.query.max_cash_price else ""
            colors = " в других цветах" if result.query.excluded_colors else ""
            lines.append(f"По {model}{colors}{budget} подходящих вариантов в прайсе сейчас нет. Посмотреть другую модель?")
            continue
        if result.storefront and not matches:
            lines.append("По каталогу магазина эта комплектация в наличии." if result.storefront == "in_stock"
                         and result.status != "unavailable" else "Эта комплектация есть в каталоге магазина.")
            if result.status == "unavailable":
                lines.append("Данные о наличии расходятся, нужно подтвердить перед покупкой.")
            lines.append("Розничную цену для Авито пока не могу подтвердить.")
        elif result.status != "exact" and (not matches or result.status == "unavailable"):
            query = result.query
            details = [query.model or query.brand or ""]
            if color := query.attributes.get("color"):
                official, localized = color_label(str(color))
                details.append(localized or official)
            if size := query.attributes.get("storage_gb"):
                details.append(f"{size // 1024} ТБ" if isinstance(size, int) and size % 1024 == 0 else f"{size} ГБ")
            target = ", ".join(filter(None, details))
            if result.status == "unavailable":
                lines.append(f"{target or 'Запрошенная комплектация'} сейчас отмечена в прайсе как недоступная.")
            else:
                if result.status == "same_model" and target:
                    lines.append(f"В актуальном прайсе нет точной комплектации: {target}.")
                else:
                    lines.append(f"Цену на {target} пока не могу подтвердить." if target else "Пока не могу подтвердить цену.")
        for match in matches:
            line = _line(match, card_markup, payment_method=payment_method)
            # The same SKU can be an exact answer to one request and an alternative to another.
            if match.differences:
                note = _substitution_note(match)
                if note not in lines:
                    lines.append(note)
            if line not in seen:
                lines.append(line)
                seen.add(line)
        if result.storefront and matches:
            availability = ("отмечена в каталоге магазина как доступная"
                            if result.storefront == "in_stock" and result.status != "unavailable"
                            else "есть в каталоге магазина")
            lines.append(f"Запрошенная комплектация {availability}. Подтверждённой цены на неё в прайсе нет.")
    return "\n".join(lines)


def present_exact_quote(results: list[SearchResult], prices: str, *, ask: bool,
                        availability: bool = False, cash: bool = False) -> str:
    matches = [match for result in results for match in _shown_matches(result)]
    if len(matches) == 1:
        if availability:
            lead = "Да, этот вариант есть в наличии."
        elif cash:
            lead = "Вот итоговая цена наличными без трейд-ина."
        else:
            return prices
        return f"{lead}\n\n{prices}"
    introduction = "Да, есть несколько вариантов в наличии." if availability else ""
    different_categories = len({result.query.category for result in results if result.query.category}) > 1
    if different_categories:
        introduction = "Да, эти товары есть в наличии." if availability else "Вот цены по каждому товару."
    if cash and not availability:
        introduction = "Вот итоговые цены наличными без трейд-ина."
    lead = f"{introduction}\n\n{prices}" if introduction else prices
    if not ask or different_categories:
        return lead
    if len(results) == 1:
        query = results[0].query
        if query.category == "computer" and re.fullmatch(r"macbook (?:air|pro) 1[3-6]", model_key(query.model or "")):
            chips = sorted({chip[0].upper() for match in matches
                            if (chip := re.search(r"\bm[1-9]\d*(?: (?:pro|max))?\b",
                                                  model_key(match.item.attributes.get("catalog_model") or "")))})
            if len(chips) > 1:
                return f"{lead}\n\nКакой процессор вам нужен — {' или '.join(chips)}?"
        attributes = [match.item.attributes.get("catalog_attributes", {}) for match in matches]
        for key, question in (
            ("storage_gb", "Какой объём памяти вам нужен?"),
            ("color", "Какой цвет вам больше подходит?"),
            ("sim", "Какой тип SIM вам нужен?"),
        ):
            if key not in query.attributes and len({row[key] for row in attributes if row.get(key)}) > 1:
                return f"{lead}\n\n{question}"
        return lead
    return f"{lead}\n\nКакой из вариантов вам ближе?"


def console_drive_answer(pending: str, results: list[SearchResult], prices: str) -> str | None:
    asked_with_drive = console_drive_question(pending)
    if asked_with_drive is None:
        return None
    drives: dict[str, str] = {}
    for result in results:
        for match in _shown_matches(result):
            model = match.item.attributes.get("catalog_model") or match.item.name
            if match.relation != "exact" or not playstation_console(model):
                return None
            edition = console_edition(model)
            drives[model] = ("disk" if "disk" in edition else "digital" if "digital" in edition else "unknown")
    editions = set(drives.values())
    if not editions:
        return None
    if len(editions) == 1:
        edition = editions.pop()
        if edition == "unknown":
            return f"В прайсе не указано, входит ли дисковод в комплект этой версии.\n\n{prices}"
        with_drive = edition == "disk"
        feature = "с дисководом" if with_drive else "без дисковода"
        if re.search(r"\bили с ним\b|\bили без\b", normalize(pending)):
            return f"Эта версия идёт {feature}.\n\n{prices}"
        answer = "Да" if with_drive == asked_with_drive else "Нет"
        return f"{answer}, это версия {feature}.\n\n{prices}"
    details = {"disk": "с дисководом", "digital": "без дисковода", "unknown": "комплектация дисководом не указана"}
    return "\n".join(f"{model} — {details[edition]}." for model, edition in drives.items()) + f"\n\n{prices}"


def explain_options(pending: str, results: list[SearchResult]) -> str | None:
    if normalize(pending) not in {"не понял какой именно", "не поняла какой именно"}:
        return None
    matches = [m for result in results for m in _shown_matches(result) if m.relation == "exact"]
    models = list(dict.fromkeys(m.item.attributes.get("catalog_model") for m in matches))
    if len(models) > 1 and all(models):
        return f"Мы смотрели несколько моделей. Какая вас интересует — {' или '.join(models[:4])}?"
    if not models or not models[0]:
        return None
    for key, question in (("ram_gb", "Сколько оперативной памяти вам нужно"),
                          ("storage_gb", "Сколько встроенной памяти вам нужно"), ("color", "Какой цвет вам ближе")):
        values = list(dict.fromkeys(m.item.attributes["catalog_attributes"].get(key) for m in matches))
        if None in values or len(values) < 2:
            continue
        choices = [f"{v} ГБ" for v in values[:4]]
        if key == "color":
            choices = [color_label(str(v))[1] or str(v) for v in values[:4]]
        return f"Все эти варианты — {models[0]}. {question} — {' или '.join(choices)}?"
    return None


def asks_future_price(pending: str) -> bool:
    return bool(_FUTURE_PICKUP.search(pending) and (_REPLY_MONEY.search(pending) or _PRICE_WORD.search(pending)))


def confirm_price(ctx: ChatContext, pending: str, results: list[SearchResult], price_text: str, *,
                  trade_in_listing: bool, card_markup: Decimal | None,
                  transfer_rate: Decimal | None = None) -> str:
    if not results or any(result.status != "exact" for result in results):
        return f"Пока не могу подтвердить финальную цену запрошенной комплектации.\n\n{price_text}"
    if asks_future_price(pending):
        return f"Сегодня действуют эти цены. К дню покупки прайс может измениться.\n\n{price_text}"

    current_prices = {int(match.item.price) for result in results for match in _shown_matches(result)}
    # «Без обмена» describes the purchase. It does not change the payment method.
    cash_requested = asks_cash(pending)
    transfer_comparison = transfer_rate is not None and not cash_requested
    card_comparison = card_markup is not None and not (cash_requested or transfer_comparison)
    if transfer_comparison:
        current_prices = {_card_total(price, transfer_rate) for price in current_prices}
    elif card_comparison and card_markup is not None:
        current_prices = {_card_total(price, card_markup) for price in current_prices}

    stated = {v for _, v in _buyer_amounts(pending)}
    previous = next((text for author, text in reversed(ctx.history) if author in ("bot", "staff")), "")
    ad_reference = bool(_AD_PRICE_REFERENCE.search(pending))
    if not stated and not ad_reference:
        field = "transfer" if transfer_comparison else "card" if card_comparison else "retail"
        stated = {int("".join(match[field].split())) for line in previous.splitlines()
                  if (match := _SENT_PRICE.fullmatch(line)) and match[field]}
        if not stated and (confirmed := re.search(
            r"\bДа, ([\d \u00a0\u202f]+) ₽ — итоговая цена при оплате (картой|наличными|переводом)\b", previous, re.I
        )) and confirmed[2].lower() == {"card": "картой", "retail": "наличными", "transfer": "переводом"}[field]:
            stated = {int("".join(confirmed[1].split()))}
    ad_prices = set(trade_in_amounts(ctx.item_price or ""))
    retail_requested = cash_requested or _RETAIL_QUESTION.search(pending)
    ad_reference = bool(ad_reference or (not retail_requested and not stated and not previous and ad_prices)
                        or (stated and stated == ad_prices and len(stated) == 1 and not previous))
    if ad_reference and trade_in_listing:
        return f"Нет, цена в объявлении действует при сдаче устройства по trade-in.\n\n{price_text}"
    if ad_reference and not stated:
        stated = ad_prices

    method = "переводом" if transfer_comparison else "картой" if card_comparison else "наличными"
    terms = f"при оплате {method} без trade-in"
    if cash_requested and card_markup is not None:
        if len(current_prices) == len(stated) == 1 and re.search(r"\bили\b", pending, re.I):
            cash = next(iter(current_prices))
            card = _card_total(cash, card_markup)
            actual = next(iter(stated))
            prefix = ("Эта сумма — при оплате наличными. " if actual == cash else
                      "Эта сумма — при оплате картой. " if actual == card else "")
            return f"{prefix}Без trade-in наличными — {format_price(cash)} ₽, картой — {format_price(card)} ₽."
        payments = {}
        for part in re.split(r"[,;\n]|\s+и\s+|\s+а\s+", pending, flags=re.I):
            amounts = [v for _, v in _buyer_amounts(part)]
            cash, card = asks_cash(part), asks_card(part)
            if cash != card and len(amounts) == 1:
                payments["cash" if cash else "card"] = amounts[0]
        if len(payments) == 2:
            cash, card = payments["cash"], payments["card"]
            if cash in current_prices and card == _card_total(cash, card_markup):
                return f"Да, наличными — {format_price(cash)} ₽, картой — {format_price(card)} ₽ без трейд-ина."
            return f"Нет, по прайсу суммы наличными и картой такие.\n\n{price_text}"
        return f"Вот актуальные цены наличными и картой без trade-in.\n\n{price_text}"
    if stated and stated == current_prices:
        if len(stated) == 1:
            return f"Да, {format_price(next(iter(stated)))} ₽ — итоговая цена {terms}."
        return f"Да, указанные цены актуальны для каждой комплектации {terms}."
    if len(stated) == 1 and stated <= current_prices:
        return f"Да, {format_price(next(iter(stated)))} ₽ — итоговая цена для варианта, указанного с этой суммой, {terms}."
    if stated:
        if len(stated) == len(current_prices) == 1:
            color = results[0].query.attributes.get("color") if len(results) == 1 else None
            if color:
                official, localized = color_label(str(color))
                return f"Нет, в цвете «{localized or official}» цена {terms} — {format_price(next(iter(current_prices)))} ₽."
            return f"Нет, итоговая цена {terms} — {format_price(next(iter(current_prices)))} ₽."
        return f"Нет, сейчас по прайсу действуют следующие цены {terms}.\n\n{price_text}"
    return price_text.replace("₽ без trade-in", "₽ наличными без trade-in") if cash_requested else price_text


def recent_retail_prices(history: list[tuple[str, str]]) -> set[int]:
    """Only use the latest actual price list presented in this dialogue."""
    for author, text in reversed(history):
        if author not in ("bot", "staff"):
            continue
        if "Подходит вам эта цена?" in text:
            update = re.search(r"Сейчас этот вариант стоит ([\d \u00a0\u202f]+) ₽", text)
            if update:
                return {int("".join(update[1].split()))}
        prices = {int("".join(match["retail"].split())) for line in text.splitlines()
                  if (match := _SENT_PRICE.fullmatch(line))}
        if prices:
            return prices
    return set()


def supplemental_question(text: str) -> str:
    """Keep an independently phrased additional question, with the catalog result as its product context."""
    parts = _SUPPLEMENT_CLAUSE.split(text)
    questions = [part.strip() for part in parts if _SUPPLEMENT.search(part) and not _PRICE_CLAUSE.search(part)]
    return "\n".join(questions)


def payment_only(pending: str) -> bool:
    if not asks_card(pending) and not any(topic.search(pending) for topic in (_CREDIT, _INSTALLMENTS, _TRANSFER)):
        return False
    if _CARD_FOLLOWUP.fullmatch(normalize(pending)):
        return False
    remainder = pending
    if _CREDIT.search(pending) or _INSTALLMENTS.search(pending):
        # A detached model/topic introduction doesn't ask for a catalogue quote.
        intro = re.match(r"^\s*(?:я\s+)?(?:про|насч[её]т)\s+([^.!?;]+)[.;]\s*", remainder, re.I)
        if intro and mentions_product(intro[1]) and not (_HOW_MUCH.search(intro[1]) or _PRICE_WORD.search(intro[1])
                                                        or _SUPPLEMENT.search(intro[1])):
            remainder = remainder[intro.end():]
        remainder = re.sub(r"\b(?:сколько(?:\s+конкретно)?\s+(?:будет\s+)?в\s+месяц|"
                           r"(?:какой\s+)?ежемесячный\s+плат[её]ж|без\s+процентов)\b", " ", remainder, flags=re.I)
    if mentions_card_fee(pending):
        remainder = re.sub(r"\bсколько\s+процент\w*\b", " ", remainder, flags=re.I)
        remainder = _CARD_FEE.sub(" ", remainder)
        remainder = re.sub(r"\b(?:почему|насколько|какая|какой|какую|при|оплате|без)\b", " ", remainder, flags=re.I)
    for topic in (_CREDIT, _INSTALLMENTS, _CARD, _TRANSFER, _BARE_TRADE_IN):
        remainder = topic.sub(" ", remainder)
    return all(_FINANCING_FILLER.fullmatch(word) for word in normalize(remainder).split())


def asks_trade_in(pending: str) -> bool:
    _, trade = separate_trade_in(pending)
    return bool(trade and not _NO_TRADE_DEVICE.search(trade) or (
        _BARE_TRADE_IN.search(pending) and not (_RETAIL_QUESTION.search(pending) or _NO_TRADE_DEVICE.search(pending))
    ))


def trade_in_only(pending: str) -> bool:
    purchase, trade = separate_trade_in(pending)
    if _NO_TRADE_DEVICE.search(pending):
        return False
    return bool((trade and not purchase) or (_TRADE_CALLBACK.search(pending) and not refers_to_listing(pending)
                                             and not mentions_product(purchase) and not _PRICE_WORD.search(purchase)))


def contextual_trade_in(pending: str) -> bool:
    return bool(_TRADE_CALLBACK.search(pending) or _TRADE_DIFFERENCE.search(pending)
                or _OWN_CAPACITY.fullmatch(pending.strip())
                or (_TRADE_CONDITION.search(pending) and not (_PRICE_WORD.search(pending)
                    or _SUPPLEMENT.search(pending) or _BUY_DEVICE.search(pending) or mentions_product(pending))))


def describes_trade_condition(pending: str) -> bool:
    return bool(_TRADE_CONDITION.search(pending))


def asks_trade_difference(pending: str) -> bool:
    return bool(_TRADE_DIFFERENCE.search(pending))


@dataclass(frozen=True)
class TradeInAssessment:
    phone: ProductQuery | None = None
    condition_known: bool = False
    limit_rub: int | None = None
    rejection: str | None = None
    needs_inspection: bool = False


def assess_trade_in(history: list[tuple[str, str]], pending: str, policy: str, *, recall_offer: bool = False) -> TradeInAssessment:
    """Rebuild the offer from customer statements, keeping retail options and staff quotes out."""
    phone = trade_in_phone(history, pending)
    if not phone and recall_offer and not _NO_TRADE_DEVICE.search(pending):
        last_offer = _last_trade_offer([*history, ("client", pending)])
        if last_offer:
            _, phone = last_offer
    if not phone:
        return TradeInAssessment()
    records = []
    active = False
    for index, (author, text) in enumerate([*history, ("client", pending)]):
        if author != "client":
            continue
        if _withdraws_trade_offer(text):
            records.clear()
            active = False
        if _NO_TRADE_DEVICE.search(text):
            continue
        _, detail = separate_trade_in(text, history[:index])
        if not detail and _OWN_DEVICE.search(text) and trade_in_followup(history[:index]) and not _BUY_DEVICE.search(text):
            detail = text
        named, remainder = _named_phone(detail)
        if named:
            same = named.brand == phone.brand and named.model == phone.model
            if not same or _REPLACES_DEVICE.search(detail):
                records.clear()
            active = same
        elif _unknown_replacement(detail):
            records.clear()
            active = False
        if active and not detail and (correction := _OWN_CAPACITY.fullmatch(text.strip())):
            detail = remainder = correction["size"]
        if active and detail:
            records.append(re.split(r"\bпри покупке\b", remainder, maxsplit=1, flags=re.I)[0])
    attributes = dict(phone.attributes)
    if records:
        attributes = {}
        for report in records:
            report = re.sub(r"\bне\s+(?:на\s+)?(?:64|128|256|512|1024)(?:\s*(?:гб|gb))?\b", "", report, flags=re.I)
            attributes.update(query_from_words(phone, report).attributes)
        phone = phone.model_copy(update={"attributes": attributes})
    # A question about the shop's device (“экран у Pixel меняли?”) is not a buyer condition report.
    report = "\n".join(part for raw in records for part in re.split(r"(?<=[.!?;])\s+|\n+", raw)
                       if not part.strip().endswith("?") or re.search(r"\b(?:сдам|сдать|примете|за стар\w*)\b", part, re.I))
    rejection = trade_in_rejection(phone, policy)
    if not rejection and re.search(r"разбита задняя крышка[^.\n]+не бер[её]м", policy, re.I):
        defects = set()
        for clause in re.split(r"[,.;!?\n]+|\s+(?:но|а)\s+", report.lower()):
            if "крышк" in clause:
                if re.search(r"не разбит|целая|без трещин", clause):
                    defects.discard("разбитая задняя крышка")
                elif "разбит" in clause and "задн" in clause:
                    defects.add("разбитая задняя крышка")
            if re.search(r"экран|диспле", clause) and "пят" in clause and "пятна на дисплее" in policy.lower():
                if re.search(r"без пят|пят[её]н нет|нет пят", clause):
                    defects.discard("пятна на дисплее")
                elif re.search(r"пятн\w* на |с пятн|на (?:экране|дисплее) пятн", clause):
                    defects.add("пятна на дисплее")
        if defects:
            rejection = f"По условиям трейд-ина {phone.model} с таким повреждением принять не сможем."
    needs_inspection = not rejection and trade_in_needs_inspection(phone, report, policy)
    limit = None if rejection or needs_inspection else trade_in_limit(phone, policy)
    return TradeInAssessment(phone, describes_trade_condition(report), limit, rejection, needs_inspection)


def asks_trade_in_estimate(pending: str) -> bool:
    return bool(_HOW_MUCH.search(pending) and (not _PRICE_WORD.search(pending) or trade_in_only(pending)) or re.search(
        r"\b(?:оцените|оценка|оценку|сколько дадите|по\s*ч[её]м\s+(?:возьм[её]те|выкупите))\b", pending, re.I,
    ))


def trade_in_needs_inspection(phone: ProductQuery | None, pending: str, policy: str) -> bool:
    if not phone:
        return False
    storage = phone.attributes.get("storage_gb")
    if isinstance(storage, int) and storage >= 512 and re.search(r"\b512\s*гб[^.\n]{0,75}менеджер", policy, re.I):
        return True
    if not re.search(r"\bменял\w*[^.\n]{0,120}менеджер", policy, re.I):
        return False
    repaired = set()
    components = {"экран": r"экран\w*|диспле\w*", "аккумулятор": r"акб|акк?ум\w*|батаре\w*",
                  "камеры": r"камер\w*", "корпус": r"корпус\w*|крышк\w*", "стекло": r"стекл\w*"}
    for clause in re.split(r"[,.;!?\n]+|\s+(?:но|а)\s+", pending.lower()):
        if re.search(r"\b(?:без ремонт\w*|не вскрывал\w*|ничего не (?:менял|замен)\w*)\b", clause):
            repaired.clear()
            continue
        parts = {name for name, words in components.items() if re.search(rf"\b(?:{words})\b", clause)}
        if re.search(r"\b(?:не\s+(?:менял|замен|поменял)\w*|родн\w*)\b", clause):
            repaired.difference_update(parts)
        elif re.search(r"\b(?:меняли|менялся|менялась|менян\w*|поменял\w*|замен[её]н\w*|заменил\w*)\b", clause):
            repaired.update(parts or {"устройство"})
    return bool(repaired)


def asks_card(pending: str) -> bool:
    payment = _NOT_CARD_PAYMENT.sub(" ", pending)
    return bool(_CARD.search(payment) or (_CARD_PRICE_CHECK.search(payment) and _REPLY_MONEY.search(payment)))


def mentions_card_fee(text: str) -> bool:
    previous_card = False
    for part in re.split(r"[.!?;\n]+|,\s*(?:а|и)\s+|\s+и\s+", text, flags=re.I):
        card = asks_card(part)
        if _CARD_FEE.search(re.sub(r"\bне дороже\b", " ", part, flags=re.I)) and (card or previous_card and re.fullmatch(
            r"(?:а |и )?(?:какая|какой|сколько|есть ли|без) (?:наценк\w*|надбавк\w*|комисси\w*|процент\w*)",
            normalize(part),
        )):
            return True
        previous_card = card
    return False


def asks_cash(pending: str) -> bool:
    pending = re.sub(r"\bне\s+(?:наличными|наличкой|налом|наликом)\b", " ", pending, flags=re.I)
    return bool(_CASH_FOLLOWUP.fullmatch(normalize(pending)) or
                re.search(r"\b(?:налом|наликом|наличными|наличкой|за нал(?:ичку|ичные)?)\b", pending, re.I))


def asks_transfer_details(pending: str) -> bool:
    return bool(_TRANSFER_DETAILS.search(pending))


def transfer_reply(pending: str, knowledge: str) -> str:
    if not _TRANSFER.search(pending):
        return ""
    for statement in re.split(r"(?<=[.!?])\s+|[;\n]+", knowledge):
        text = statement.strip()
        if re.match(r"^(?:оплата\s+)?переводом\s*(?:[—–-]\s*)?(?:плюс\s+|\+)\s*\d+(?:[,.]\d+)?\s*%", text, re.I):
            return text.rstrip(".") + "."
    if asks_transfer_details(pending):
        return ""
    return "Пока не могу подтвердить условия оплаты переводом."


def financing_reply(pending: str) -> str:
    """The store currently offers neither credit nor instalments through Avito."""
    question = _NOT_FINANCING.sub(" ", pending)
    credit, instalments = _CREDIT.search(question), _INSTALLMENTS.search(question)
    if credit and instalments:
        return "Кредит и рассрочка недоступны."
    if credit:
        return "Кредит недоступен."
    if instalments:
        return "Рассрочка недоступна."
    return ""


def monthly_payment_followup(text: str, history: list[tuple[str, str]]) -> bool:
    if not _MONTHLY_PAYMENT.search(text):
        return False
    # Only inherit financing from the immediately preceding answer. A mention
    # several products ago cannot establish what this payment refers to.
    last_reply = next((msg for author, msg in reversed(history) if author in ("bot", "staff")), "")
    return bool(financing_reply(last_reply) and re.fullmatch(
        r"(?:а |и |тогда |ну |это |по |на |сколько |будет |платить |конкретно |рублей |плат[её]ж |"
        r"платежа |если |\d{1,2} |месяц(?:ев|а)? |в |ежемесячно |помесячно )+", normalize(text) + " "))


def current_payment_knowledge(knowledge: str) -> str:
    """Replace a legacy credit surcharge before the model sees the store's terms."""
    return re.sub(r"\b(?:кредит|рассрочка)\s*[-–—:]\s*(?:плюс\s*|\+\s*)\d+(?:[.,]\d+)?\s*%"
                  r"(?:\s+к\s+(?:цене|стоимости))?", "Кредит и рассрочка недоступны", knowledge, flags=re.I)


def check_financing_claims(reply: str) -> str:
    """Keep stale financing offers from free-form replies and legacy verbatim rules."""
    parts = re.split(r"(?<=[.!?])(?=\s)|(?<=\n)", reply)
    for index, part in enumerate(parts):
        policy = financing_reply(part)
        if re.search(r"\b(?:недоступ\w*|нет|не (?:оформляем|предоставляем|выда[её]м))\b", part, re.I):
            continue
        if policy and re.search(r"(?:\b(?:плюс|доступен|доступна|доступны|предоставляем|выда[её]м|"
                                r"оформляем|одобрен\w*|возможен|возможна|можно оформить)\b|\+\s*\d+\s*%)", part, re.I):
            parts[index] = part[:len(part) - len(part.lstrip())] + policy
    return "".join(parts)


def transfer_markup(terms: str) -> Decimal | None:
    rate = re.search(r"(?:плюс\s+|\+)\s*(\d+(?:[,.]\d+)?)\s*%", terms, re.I)
    return Decimal(rate[1].replace(",", ".")) if rate else None


def asked_for_trade_in_details(history: list[tuple[str, str]]) -> bool:
    return any(_TRADE_CONTEXT.search(text) and _TRADE_DEVICE_REQUEST.search(text)
               for author, text in history if author in ("staff", "bot"))


_PAST_OFFER = re.compile(r"\b(?:я|мы|перепутал[аи]? цвета и)\s+(?:(?:ошибочно|раньше|вам|по ошибке)\s+)*"
                         r"(?:назвал[аи]?|посчитал[аи]?|показал[аи]?|предложил[аи]?)\s+"
                         r"(?:(?:цену|за|для|на|вам)\s+)*$", re.I)


def without_past_finish_mentions(text: str, previous_finishes: set[str]) -> str:
    """Exclude a verified reference to the previous offer from checks on the current one."""
    if previous_finishes:
        for start, end, shade in reversed(color_spans(text)):
            if shade in previous_finishes and _PAST_OFFER.search(text[:start]):
                text = text[:start] + text[end:]
    return text


def without_retail_prices(reply: str, *, availability_confirmed: bool = False, financing_answered: bool = False,
                          card_answered: bool = False, previous_finishes: set[str] | None = None) -> str:
    """Leave retail prices to the catalog, including statements about whether they are known."""
    if card_answered and mentions_card_fee(reply):
        # A model may put the card reminder and the requested warranty in the same sentence.
        reply = re.sub(r"(?:,\s*(?:(?:а|и)\s+)?|\s+и\s+)(?=(?:гаранти|доставк|самовывоз|"
                       r"кредит|рассрочк|(?:при оплате )?картой|по карте|переводом))",
                       "\n", reply, flags=re.I)
    kept = []
    for clause in _SUPPLEMENT_CLAUSE.split(reply):
        if card_answered and mentions_card_fee(clause) and not _SERVICE_FEE.search(clause):
            continue
        if financing_answered and (_CREDIT.search(clause) or _INSTALLMENTS.search(clause)):
            continue
        if availability_confirmed and _STOCK_DENIAL.search(clause):
            continue
        amounts = trade_in_amounts(clause)
        service_fee = _SERVICE_FEE.search(clause) and (not amounts or max(amounts) < MIN_QUOTED_PRICE)
        mentions_old_offer = bool(previous_finishes and without_past_finish_mentions(clause, previous_finishes) != clause)
        if service_fee or not amounts and (mentions_old_offer or not _PRICE_CLAUSE.search(clause)):
            kept.append(clause.strip())
    text = " ".join(part for part in kept if part)
    return text[:1].upper() + text[1:]


def without_trade_in_restatement(reply: str) -> str:
    return " ".join(part.strip() for part in _SUPPLEMENT_CLAUSE.split(reply) if part.strip()
                    and not re.search(r"\b(?:trade[\s-]*in|трейд[\s-]*ин|в зач[её]т)\b", part, re.I)
                    and not (_TRADE_DEVICE_REQUEST.search(part) and re.search(
                        r"аккумулятор|внешн\w*\s+состояни|оценк|вилк|состояни\w*\s+(?:устройства|телефона)", part, re.I)))


def remove_buyer_voice(reply: str, pending: str) -> str:
    original = {normalize(line) for line in pending.splitlines() if len(normalize(line)) >= 15}
    blocks = []
    for block in re.split(r"\n\s*\n", reply):
        if normalize(block) in original or _BUYER_VOICE.search(block):
            continue
        sentences = re.split(r"(?<=[.!?])\s+", block.strip())
        kept = []
        for sentence in sentences:
            if normalize(sentence) in original or _BUYER_VOICE.search(sentence):
                break
            kept.append(sentence)
        if kept and (validated := " ".join(kept).strip()):
            blocks.append(validated)
    return "\n\n".join(blocks)
