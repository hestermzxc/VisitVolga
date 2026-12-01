"""Разделы верхнего уровня инфоблока «Афиша»."""
import datetime as dt
import re


GENRES = {
    'Мастер-классы': r'мастер[ -]?класс\w*|воркшоп\w*',
    'Лекции': r'лекци\w*|лектори\w*',
    'Выставки': r'выставк\w*|выставочн\w*|экспозици\w*|вернисаж\w*',
    'Спорт': r'спорт\w*|соревновани\w*|матч\w*|турнир\w*|забег\w*|бег|футбол\w*|хокке\w*',
    'Концерты': r'концерт\w*|рок|живая музыка|чувашская эстрада|трибьют\w*',
}
CHILD = r'детям|для детей|для малышей|детск\w*|утренник\w*|сказк\w*'
CULTURE = r'театр\w*|спектакл\w*|комеди\w*|драм\w*|опер\w*|балет\w*|сказк\w*|кино\w*|фильм\w*|экскурси\w*|фестивал\w*|литературн\w*|танц\w*|вечеринк\w*|ярмарк\w*|караоке|гастрол\w*|стенд[аэ]п\w*|stand[ -]up|квн|мюзикл\w*|трагеди\w*'


def event_sections(candidate, venue, today):
    title = candidate['sitename'].casefold().replace('ё', 'е')
    # Жанр перед кавычками описывает событие, слова внутри могут быть частью названия.
    kind = re.sub(r'«[^»]*»', ' ', title).strip() or title
    tags = candidate['tags'].casefold().replace('ё', 'е')
    text = re.sub(r'[‑–—]', '-', ' '.join((tags, kind, candidate.get('section_genre', '').casefold())))
    def matches(pattern):
        return re.search(r'\b(?:' + pattern + r')\b', text)

    sections = [section for section, pattern in GENRES.items() if matches(pattern)]
    if not sections and matches(CULTURE):
        sections.append('Культура')
    audience = ' '.join((title, tags, candidate.get('raw', '').casefold()))
    if matches(CHILD) and not re.search(r'для взрослых|\b(?:16|18)\s*\+', audience):
        sections.append('Детям')
    if re.search(r'\bмосковск\w* набережн\w*\b', venue, re.I):
        sections.append('Московская набережная')
    if 'must visit' in {tag.strip() for tag in re.split(r'[,;]', tags)}:
        sections.append('Must Visit')

    saturday = today + dt.timedelta(days=5 - today.weekday())
    for day in (saturday, saturday + dt.timedelta(days=1)):
        if day < today:
            continue
        if candidate['dates']:
            occurs = day in candidate['dates']
        else:
            occurs = candidate['d1'] <= day <= candidate['d2']
        if occurs:
            hours = candidate.get('hours', '').casefold()
            excluded = hours.partition('кроме ')[2]
            if excluded and ('выходн' in excluded or ('суббот' if day.weekday() == 5 else 'воскресен') in excluded):
                continue
            sections.append('Ближайшие выходные')
            break
    return sections
