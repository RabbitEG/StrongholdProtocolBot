"""Keep a hypothetical grant out of the guaranteed next-round ledger."""
import re

from .round_sale_context import _N


_CASH = r"(?:额外|多|再)(?:领|给|送|发|拿|加)?"+_N+r"[块元]钱?|加"+_N+r"[块元]钱?"
_FREE = r"(?:额外|多)?(?:领|送|给|拿)?"+_N+r"次(?:免刷|免费手?刷)新?"
_JOIN = r"(?:或是|或者|还是|或|和|与|、)"
_OFFER = re.compile(r"(?:(?:假设|假如|如果|若|要是)?下(?:一)?轮(?:开店前)?(?:可以|能|可)?(?:改成|改为)?)?"
                    r"(?:(?:"+_CASH+r")"+_JOIN+_FREE+r"|"+_FREE+_JOIN+r"(?:"+_CASH+r"))"
                    r"(?:[，,]?(?:二选一|只选[一1]个|只能选[一1]项))?")
_AFTER = re.compile(r"(?:再在)?下(?:一)?轮开店前(?:再)?选|过轮前(?:再)?选|"
                    r"等(?:这轮|本轮)(?:结束|买完|买好)(?:再)?选|等锁完店再选")
_NOW = re.compile(r"(?:必须|只能|得|要)现在(?:就)?选(?:好)?")
_REJECT = re.compile(r"已(?:经)?(?:领|选|拿了)|都给|都拿|合用|一起领|同时领|同时加|随机|三选一|"
                     r"开店后|开出后|看(?:过|完)?下轮|先看首排|下轮先看|不能等|只能提前|手刷上限也|"
                     r"选完再锁|先选再锁|先选再买|锁店之前|不算手刷|不占上限|不占次数|免刷不占|开店以后|先刷再选|开店后再选|也可以都|改成三选")


def _amounts(m,number):
    one,two,free,other,three,four = m.groups()
    cash,grant = number(one or two or three or four),number(free or other)
    if 1<=cash<=200 and 1<=grant<=200:
        return dict(cash=cash,free=grant)


def candidate(text):
    return "免" in text and ("选" in text or "还是" in text) and _OFFER.search(text)


def read(text,number):
    offers = list(_OFFER.finditer(text))
    if len(offers)!=1 or _REJECT.search(text):
        return
    m = offers[0]
    if "下" not in m[0] or not (amounts := _amounts(m,number)):
        return
    later,now = _AFTER.search(text),_NOW.search(text)
    if not later and not now or later and now and not re.search("比|相比|对比",text):
        return
    if now and not later:
        amounts["timing"] = "now"
    # A question about deciding whether to lock is not a ban on locking.
    if re.match(r"(?:或者?|、|还是)(?:额外|多|加|送)?[0-9一二三四五六七八九十两]",text[m.end():]):
        return
    clean = text[:m.start()]+text[m.end():]
    clean = re.sub(r"(?:等)?(?:这轮|本轮)(?:买完|买好)[，,、]?(?:决定)?(?:锁不锁(?:店)?)?", "",clean)
    clean = re.sub(r"(?:决定|看)(?:要不要锁(?:店)?|锁不锁(?:店)?)","",clean)
    return amounts,clean


def revised(text,old,number):
    if _NOW.fullmatch(text):
        return dict(old,timing="now")
    if _AFTER.fullmatch(re.sub(r"^(?:改成|改为|可以|能)","",text)):
        return {k:old[k] for k in ("cash","free")}
    if m:=_OFFER.fullmatch(re.sub(r"^(?:改成|改为|换成)","",text)):
        if amounts:=_amounts(m,number):
            return {**old,**amounts}
