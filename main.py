import os
import uuid
import shutil
from typing import List
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, status
from pydantic import EmailStr

app = FastAPI(
    title="Recruitment Application System",
    description="Hệ thống lưu trữ file tuyển dụng an toàn, chống tràn RAM và Rollback file rác",
    version="1.0.0"
)

# Khởi tạo các thư mục lưu trữ
DIR_TEMP = "uploads/temp"
DIR_CV = "uploads/resumes"
DIR_AVATAR = "uploads/avatars"

for path in [DIR_TEMP, DIR_CV, DIR_AVATAR]:
    os.makedirs(path, exist_ok=True)

# Cấu hình giới hạn kích thước
MAX_CV_SIZE = 10 * 1024 * 1024     
MAX_AVATAR_SIZE = 3 * 1024 * 1024    
CHUNK_SIZE = 1024 * 1024              

APPLICATIONS_DB = set()

# Bẫy 5: Chữ ký nhị phân Magic Bytes kiểm tra nội dung thực của file
MAGIC_SIGNATURES = {
    "pdf": [b"%PDF-"],
    "docx": [b"PK\x03\x04"],
    "jpg": [b"\xff\xd8\xff"],
    "png": [b"\x89PNG\r\n\x1a\n"]
}

async def save_file_stream_temp(upload_file: UploadFile, max_size: int, allowed_exts: List[str]) -> str:
    filename = upload_file.filename or ""
    ext = filename.split(".")[-1].lower() if "." in filename else ""
    
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Định dạng .{ext} không hợp lệ. Chỉ chấp nhận: {allowed_exts}"
        )

    # Bẫy 4: Đổi tên file ngẫu nhiên bằng UUID để tránh trùng lặp khi nhiều người upload cùng lúc
    temp_file_path = os.path.join(DIR_TEMP, f"{uuid.uuid4()}.{ext}")
    total_size = 0
    first_chunk = True

    try:
        with open(temp_file_path, "wb") as f:
            while chunk := await upload_file.read(CHUNK_SIZE):
                total_size += len(chunk)
                
                # Bẫy 1 & Bẫy 2: Ngắt ghi ngay khi vượt dung lượng, giải phóng RAM
                if total_size > max_size:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"File vượt quá dung lượng tối đa cho phép ({max_size // (1024 * 1024)}MB)"
                    )
                
                # Bẫy 5: Kiểm tra chữ ký Magic Bytes ở khối dữ liệu đầu tiên
                if first_chunk:
                    is_valid = any(chunk.startswith(sig) for e in allowed_exts for sig in MAGIC_SIGNATURES.get(e, []))
                    if not is_valid:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Nội dung file '{filename}' không khớp với định dạng mở rộng (Phát hiện giả mạo)"
                        )
                    first_chunk = False
                
                f.write(chunk)
        return temp_file_path
    except Exception:
        # Xóa ngay file tạm nếu có lỗi trong quá trình stream
        if os.path.exists(temp_file_path):
            os.remove(temp_file_path)
        raise

@app.post("/api/v1/applications", status_code=status.HTTP_201_CREATED)
async def submit_application(
    full_name: str = Form(...),
    email: EmailStr = Form(...),
    phone_number: str = Form(...),
    position: str = Form(...),
    cv: UploadFile = File(...),
    avatar: UploadFile = File(...)
):
    # Kiểm tra ứng viên nộp trùng cùng 1 vị trí
    db_key = (email.lower(), position.strip().lower())
    if db_key in APPLICATIONS_DB:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ứng viên đã nộp hồ sơ vào vị trí này trước đó"
        )

    temp_files = []
    saved_official_files = []

    try:
        # 1. Ghi file theo chunk vào thư mục tạm
        cv_temp = await save_file_stream_temp(cv, MAX_CV_SIZE, ["pdf", "docx"])
        temp_files.append(cv_temp)

        avatar_temp = await save_file_stream_temp(avatar, MAX_AVATAR_SIZE, ["jpg", "png"])
        temp_files.append(avatar_temp)

        # 2. Bẫy 3: Atomic Move - Chỉ chuyển vào thư mục chính thức khi cả 2 file đều hợp lệ
        cv_official = os.path.join(DIR_CV, f"{uuid.uuid4()}_{cv.filename}")
        shutil.move(cv_temp, cv_official)
        saved_official_files.append(cv_official)

        avatar_official = os.path.join(DIR_AVATAR, f"{uuid.uuid4()}_{avatar.filename}")
        shutil.move(avatar_temp, avatar_official)
        saved_official_files.append(avatar_official)

        # 3. Ghi nhận Database
        APPLICATIONS_DB.add(db_key)

        return {
            "status": "Success",
            "message": "Nộp hồ sơ ứng tuyển thành công",
            "data": {
                "candidate": full_name,
                "email": email,
                "position": position
            }
        }
    except Exception as e:
        # Bẫy 3: ROLLBACK - Dọn sạch toàn bộ file tạm và file chính thức nếu có bất kỳ lỗi nào
        for f in temp_files + saved_official_files:
            if os.path.exists(f):
                os.remove(f)
        raise e