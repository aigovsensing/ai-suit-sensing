"""소송이 AI 와 관련 있는지 가리는 단서 검사 (표준 라이브러리만 사용).

CourtListener 검색은 의미 검색 + 최신순이라 항공권 담합, 특허, 의료비 소송 같은 무관한 소장도
함께 나온다. 여기서는 '단서가 있는가'만 본다. 단서가 없다고 무관하다고 확정하지는 않으므로
호출하는 쪽은 결과를 버리지 말고 따로 표시하거나 기록해야 한다.

tracker/src, analyzer/src, dashboard/collector 의 relevance.py 는 내용이 같아야 한다(테스트로 확인).
"""
import re

# 소송에 이름이 나오는 것만으로 AI 관련으로 볼 수 있는 회사. Google·Meta·Amazon 처럼
# 다른 사업이 큰 회사는 넣지 않는다.
_COMPANIES = (
    r"open\s?ai|\banthropic|\bx\.?ai\b|super ?intelligence corp|midjourney|stability ai|perplexity|suno\b|"
    r"\budio\b|uncharted labs|eleven ?labs|runway ai|character\.?(?:ai| technologies)|cohere\b|databricks|"
    r"mosaicml|eleuther|hugging ?face|deepseek|mistral ai|\bnvidia\b|inflection ai|scale ai|clearview ai|\blovo\b"
)
_TERMS = (
    r"artificial intelligence|\bgenerative|machine[- ]learning|deep[- ]?learning|neural network|chatbot|chatgpt|"
    r"\bgpt-?\d|\bllms?\b|language models?|foundation models?|diffusion model|training data|deep ?fake|"
    r"voice clon|\bllama\b|stable diffusion|copilot|facial recognition|"
    r"\btrain(?:s|ed|ing)?\b[^.]{0,80}\b(?:models?|algorithms?)\b|\bmodels?\b[^.]{0,40}\btrain(?:ed|ing)\b|"
    r"인공 ?지능|생성형|기계 ?학습|머신 ?러닝|딥러닝|언어 ?모델|파운데이션 ?모델|챗봇|챗gpt|딥페이크|"
    r"학습 ?(?:용 ?)?데이터|데이터 ?학습|모델 ?학습|얼굴 ?인식|음성 ?(?:복제|합성)"
)
_LOWER = re.compile(rf"{_COMPANIES}|{_TERMS}", re.I)
_UPPER = re.compile(r"(?<![A-Za-z0-9])(?:AI|A\.I\.|GenAI)(?![A-Za-z0-9])")  # 대문자만: 'ai' 는 이름·주소에 흔하다


def ai_related(*texts) -> bool:
    text = re.sub(r"https?://\S+", " ", " ".join(str(t) for t in texts if t))
    return bool(_UPPER.search(text) or _LOWER.search(text))
