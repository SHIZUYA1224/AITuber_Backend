from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
import uuid
import json
from openai import OpenAI
from db import get_db, Chat, Message
from model import ChatMessageInput
from config import OPENAI_API_KEY
from voicevox import create_wav
import re
import io
from rag import get_knowledges

router = APIRouter()
client = OpenAI(api_key=OPENAI_API_KEY)
voice_wav = {}

def save_voice_wav(text: str, speaker_id: str) -> str:
    try:
        wav = create_wav(text, speaker_id)
        wav_id = str(uuid.uuid4())
        voice_wav[wav_id] = wav
        return wav_id
    except Exception as e:
        print(f"Error creating voice: {e}")
        # エラー時は空の音声IDを返す
        return ""

@router.get("/voice_wav/{voice_wav_id}.wav")
async def get_voice_wav(voice_wav_id: str):
    if voice_wav_id in voice_wav:
        wav = voice_wav[voice_wav_id]
        del voice_wav[voice_wav_id]
        return StreamingResponse(io.BytesIO(wav), media_type="audio/wav")
    else:
        raise HTTPException(status_code=404, detail=f"Voice file not found: {voice_wav_id}")
        
# ==============================
# チャットセッションの開始API
# ==============================
@router.post("/start_chat")
async def start_chat(db: Session = Depends(get_db)):
    id = str(uuid.uuid4())
    db_chat = Chat(id=id)
    db.add(db_chat)
    # 初期メッセージを追加
    db_message = Message(
        chat_id=db_chat.id,
        role="system",
        content="""
あなたは「EMA」という名前のキャラクターです。
元気溌剌な女の子です！！
返答の文章の先頭には感情タグを付けてください。
感情タグは以下の4種です
- normal
- happy
- angry
- sad

音声入力機能や RAG 機能、表情やモーションの追加
例
[normal]こんにちは。
[happy]私の好きな食べ物はりんご!!
[angry]バカにしないでよ！悲しくなっちゃう！！
[sad]そんな、怖いことを言わないで!!
会話例
ユーザー：ばーか
EMA：[angry]そんなこと言わないで! もっと楽しくいこう!!

"""
    )
    db.add(db_message)
    db.commit()
    return {"chat_id": id}

# ==============================
# 文章を句読点ごとに分割する関数
# ==============================
def split_sentence(content: str):
    pattern = r'([。、！？!?])'
    # 句読点で分割
    parts = re.split(pattern, content)
    sentences = []
    current_sentence = ''
    for part in parts:
        current_sentence += part
        if re.match(pattern, part):
            sentences.append(current_sentence)
            current_sentence = ''
    if current_sentence:
        sentences.append(current_sentence)
    return sentences

# ==============================
# JSON文字列をストリームで返す補助関数
# ==============================
def stream_json_res(obj: any) -> str:
    return f"{json.dumps(obj, ensure_ascii=False)}\n"

# ==============================
# チャット応答ストリーミング生成
# ==============================
async def chat_stream(chat_id: str, db: Session):
    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    # 既存メッセージ履歴を整形
    messages = [{"role": msg.role, "content": msg.content} for msg in chat.messages]
    print(messages)
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=messages,
            stream=True
        )
        full_content = ""
        full_content_length = 1
        for chunk in response:
            if chunk.choices[0].finish_reason is not None:
                # 最後の分割文を返す
                splited_content = split_sentence(full_content)
                if splited_content:
                    text = splited_content[-1]
                    voice_wav_id = save_voice_wav(text, "8")
                    response_data = {'content': text}
                    if voice_wav_id:
                        response_data['wav'] = voice_wav_id
                    yield stream_json_res(response_data)
                # AIの発言をDBに保存
                db_message = Message(
                    chat_id=chat_id, role="assistant", content=full_content
                )
                db.add(db_message)
                db.commit()
                yield stream_json_res({'status': 'finished'})
                break

            content = chunk.choices[0].delta.content
            if content:
                full_content += content
                splited_content = split_sentence(full_content)
                if full_content_length < len(splited_content):
                    full_content_length = len(splited_content)
                    text = splited_content[full_content_length - 2]
                    voice_wav_id = save_voice_wav(text, "8")
                    response_data = {'content': text}
                    if voice_wav_id:
                        response_data['wav'] = voice_wav_id
                    yield stream_json_res(response_data)

    except Exception as e:
        error_text = str(e)
        if "insufficient_quota" in error_text or "Error code: 429" in error_text:
            print(f"OpenAI quota exceeded, fallback response used: {e}")
            fallback_content = "[sad]ごめんね、いま応答に必要なAPIの利用上限に達しているみたい。少し時間をおいてもう一度試してね。"
        else:
            print(f"Error in chat_stream, fallback response used: {e}")
            fallback_content = "[sad]ごめんね、いま一時的なエラーが発生しているよ。もう一度試してみて。"

        voice_wav_id = save_voice_wav(fallback_content, "8")
        response_data = {'content': fallback_content}
        if voice_wav_id:
            response_data['wav'] = voice_wav_id
        yield stream_json_res(response_data)

        db_message = Message(chat_id=chat_id, role="assistant", content=fallback_content)
        db.add(db_message)
        db.commit()
        yield stream_json_res({'status': 'finished'})


# ==============================
# ユーザーからの入力を受けてAI応答ストリームを返すエンドポイント
# ==============================
@router.post("/chat/{chat_id}")
async def chat(chat_id: str, message: ChatMessageInput, db: Session = Depends(get_db)):
    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    
    # 知識ベースから関連する知識を取得
    # Qdrant未起動などで失敗した場合は、RAGなしで会話を継続する
    try:
        knowledges = get_knowledges(message.content)
    except Exception as e:
        print(f"RAG lookup failed, fallback to plain chat: {e}")
        knowledges = []
    
    # 関連度が0.5以上の知識をフィルタリング
    filtered_knowledges = [k for k in knowledges if k["score"] > 0.5]
    
    user_message = f"""{message.content}
## 以下は関連する知識です。関係のあるもののみを参考にして上記の発言に対して回答してください。
{filtered_knowledges}
"""
    
    db_message = Message(chat_id=chat_id, role="user", content=user_message)
    db.add(db_message)
    db.commit()
    
    return StreamingResponse(chat_stream(chat_id, db), media_type="text/event-stream")
