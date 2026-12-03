# FITIF 프로젝트 개요

FITIF는 중년층과 노년층 제2형 당뇨병 환자를 초기 대상으로 하는 팀 기반 LLM 건강관리 프로젝트다. 사용자 담당 범위는 Gemma의 중노년층 특화 파인튜닝, 의료 RAG, AI 기능 연동이다.

목표는 STT 기반 한국어 일상 대화로 혈압·혈당·진료기록·생활정보를 수집해 환자별 종단 데이터를 관리하는 것이다. 운동·식이 관련 근거와 맞춤형 건강관리 안내를 쉬운 말로 제공하고 의료 안전성과 개인정보 보호를 검증한다.

## 현재 구성

| 구성 | 구현과 연결 |
| --- | --- |
| [frontend](../frontend/package.json) | React 회원 인증·혈당 화면과 API 호출. 혈당 API 계약에는 차이가 있다. |
| [backend](../backend/main.py) | FastAPI 회원 인증 및 PostgreSQL 기반 CGM 조회. |
| [db](../db/schema.sql) | 회원·방문·진단·처방·활력징후·CGM 데이터 구조. |
| [ingest](../ingest/05_cgm_load.py) | 회원·진료·처방·활력징후·CGM 적재 스크립트. |
| [llm_app](../llm_app/main.py) | Ollama HTTP 호출과 환자 정보 도구를 갖춘 채팅 서비스. |
| [medical_rag](../medical_rag/README.md) | 검수·권한 확인·청킹·로컬 BM25 검색을 갖춘 독립 모듈. |
| [ocr_loader](../ocr_loader/README.md) | 파싱된 OCR 결과를 진료·처방 데이터로 적재하는 경로. |

## 목표 구조

React에서 텍스트나 STT 입력을 받고, 인증·인가된 환자 기록은 DB에서 조회하며, 일반 의료 근거는 별도 RAG 경로에서 검색한다. Gemma는 근거와 불확실성을 표시하는 쉬운 한국어 응답을 구성한다. STT·TTS 연결, 파인튜닝과 Gemma-RAG 통합은 계획이다. 구현 및 검증 범위는 [개발 상태](DEVELOPMENT_STATUS.md)에 기록한다.
