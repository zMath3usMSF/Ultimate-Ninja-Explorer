"""Names of the characters by the code in the names of the files (2nrtbod1.ccs). The last letter changes with the
version: w is the one of Shippuden, v a transformation."""
import re

CHARACTERS = {
    'asm asw': 'Asuma', 'ank': 'Anko', 'chy cyb': 'Chiyo', 'ddr': 'Deidara', 'fir': 'First Hokage',
    'sec': 'Second Hokage', 'hkg': 'Third Hokage', 'fou': 'Fourth Hokage', 'gar gaw gav': 'Gaara', 'guy guw': 'Might Guy',
    'hak': 'Haku', 'hdn': 'Hidan', 'hnb': 'Hanabi', 'hnt hnw': 'Hinata', 'ino inw': 'Ino', 'itc itw': 'Itachi',
    'jrb jrv': 'Jirobo', 'jry jrw': 'Jiraiya', 'jug': 'Jugo', 'kar': 'Karin', 'kbt kbw': 'Kabuto', 'kdm kdv': 'Kidomaru',
    'khm': 'Konohamaru', 'kib kiw': 'Kiba', 'kks kkw kkz': 'Kakashi', 'kmm kmv': 'Kimimaro', 'knk knw': 'Kankuro',
    'knn': 'Konan', 'krn krw': 'Kurenai', 'ksm ksw': 'Kisame', 'kzu': 'Kakuzu', 'nej new': 'Neji',
    'nrt nrw nrv nrx nwv nwx nwz': 'Naruto', 'obt': 'Obito', 'orc orw': 'Orochimaru', 'pea peb pec': 'Pain',
    'roc row rov': 'Rock Lee', 'sai': 'Sai', 'sch scv sco': 'Sasori', 'sgt': 'Suigetsu', 'sik siw': 'Shikamaru',
    'sin snw': 'Shino', 'skn skv': 'Sakon', 'skr skw': 'Sakura', 'ssk ssw ssv ssx': 'Sasuke', 'szn szw': 'Shizune',
    'ten tew': 'Tenten', 'tmr tmw': 'Temari', 'tnd tnw': 'Tsunade', 'tob': 'Tobi', 'tyo tyw tov': 'Choji',
    'tyy tyv': 'Tayuya', 'ukn ukv': 'Ukon', 'ymt': 'Yamato', 'zbz': 'Zabuza', 'cmn': 'common to all'}
_BY_CODE = {c: name for codes, name in CHARACTERS.items() for c in codes.split()}


def character(code):
    return _BY_CODE.get(code, code)


def label(name):
    """'Naruto' of 2nrtbod1.ccs"""
    m = re.match(r'(?:adv)?[0-9dp]([a-z]{3})(?:bod|spl|ult|\d|_|\.|[a-z]{3}\d*\.)', name.lower())
    return _BY_CODE.get(m[1], '') if m else ''
