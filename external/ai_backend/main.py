from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from volcenginesdkarkruntime import Ark
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

app = FastAPI(title="豆包AI中转服务")

# 跨域允许安卓APP访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 初始化豆包客户端
try:
    ark_client = Ark(
        api_key=os.getenv("ARK_API_KEY"),
        base_url=os.getenv("ARK_BASE_URL")
    )
    endpoint_id = os.getenv("ARK_ENDPOINT")
except Exception as e:
    print("密钥配置错误", e)

# 请求实体
class ChatReq(BaseModel):
    content: str       # 用户提问内容
    system_prompt: str = "你是智能助手，简洁友好回答问题"

# AI对话接口
@app.post("/api/chat")
async def chat_ai(req: ChatReq):
    try:
        messages = [
            {"role": "system", "content": req.system_prompt},
            {"role": "user", "content": req.content}
        ]
        res = ark_client.chat.completions.create(
            model=endpoint_id,
            messages=messages,
            temperature=0.7
        )
        return {
            "code": 200,
            "msg": "success",
            "data": res.choices[0].message.content
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)