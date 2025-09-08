"""
Sistema de Contatos - Versão Corrigida
Melhorias no parsing de CSV e estrutura de dados
"""

from fastapi import FastAPI, File, UploadFile, HTTPException, Request, Query, Depends, Security, status
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, String, Integer, Boolean, DateTime, Text, CHAR, VARCHAR, func, or_
from sqlalchemy.orm import sessionmaker, declarative_base, Session
from pydantic import BaseModel, validator
import pandas as pd
import os
import re
from datetime import datetime
from typing import Optional, List
import logging
import tempfile
import chardet
import csv
from pathlib import Path
import io

# Configuração de logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configurações
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/contatos.db")
SECRET_KEY = os.getenv("SECRET_KEY", "default_secret_key")
MAX_UPLOAD_SIZE = int(os.getenv("MAX_UPLOAD_SIZE", "52428800"))  # 50MB
MAX_RECORDS_PER_IMPORT = 11000

# Criar diretórios
for folder in ["data", "uploads", "exports", "logs", "templates", "static"]:
    Path(folder).mkdir(parents=True, exist_ok=True)

# Banco de dados
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

# Autenticação
security = HTTPBearer()
VALID_TOKENS = {SECRET_KEY: "admin"}

async def get_current_user(credentials: HTTPAuthorizationCredentials = Security(security)):
    token = credentials.credentials
    if token not in VALID_TOKENS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return VALID_TOKENS[token]

# Modelos Pydantic
class ContatoBase(BaseModel):
    nome_do_contato: Optional[str] = None
    primeiro_nome: Optional[str] = None
    razao_social: Optional[str] = None
    nome_da_empresa: Optional[str] = None
    telefone1: Optional[str] = None
    pais_telefone1: Optional[str] = "BR"
    telefone2: Optional[str] = None
    pais_telefone2: Optional[str] = None
    telefone3: Optional[str] = None
    pais_telefone3: Optional[str] = None
    email1: Optional[str] = None
    email2: Optional[str] = None
    cidade: Optional[str] = None
    estado: Optional[str] = None
    cep: Optional[str] = None
    cnpj_ou_cpf: Optional[str] = None
    endereco: Optional[str] = None

# Modelo SQLAlchemy
class Contato(Base):
    __tablename__ = "contatos"
    
    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    nome_do_contato = Column(VARCHAR(255), index=True)
    primeiro_nome = Column(VARCHAR(100))
    razao_social = Column(VARCHAR(255), index=True)
    nome_da_empresa = Column(VARCHAR(255))
    telefone1 = Column(VARCHAR(20), index=True)
    pais_telefone1 = Column(CHAR(3), default="BR")
    telefone2 = Column(VARCHAR(20))
    pais_telefone2 = Column(CHAR(3))
    telefone3 = Column(VARCHAR(20))
    pais_telefone3 = Column(CHAR(3))
    email1 = Column(VARCHAR(320), index=True)
    email2 = Column(VARCHAR(320))
    cidade = Column(VARCHAR(100), index=True)
    estado = Column(CHAR(2), index=True)
    cep = Column(VARCHAR(10))
    cnpj_ou_cpf = Column(VARCHAR(20))
    endereco = Column(Text)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    ativo = Column(Boolean, default=True)
    
    def to_dict(self):
        return {
            'id': self.id,
            'nome_do_contato': self.nome_do_contato,
            'primeiro_nome': self.primeiro_nome,
            'razao_social': self.razao_social,
            'nome_da_empresa': self.nome_da_empresa,
            'telefone1': self.telefone1,
            'pais_telefone1': self.pais_telefone1,
            'telefone2': self.telefone2,
            'pais_telefone2': self.pais_telefone2,
            'telefone3': self.telefone3,
            'pais_telefone3': self.pais_telefone3,
            'email1': self.email1,
            'email2': self.email2,
            'cidade': self.cidade,
            'estado': self.estado,
            'cep': self.cep,
            'cnpj_ou_cpf': self.cnpj_ou_cpf,
            'endereco': self.endereco,
            'data_cadastro': self.created_at.strftime('%Y-%m-%d') if self.created_at else None,
            'ativo': self.ativo
        }

Base.metadata.create_all(bind=engine)

# FastAPI App
app = FastAPI(title="Sistema de Contatos", version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Servir arquivos estáticos
app.mount("/static", StaticFiles(directory="static"), name="static")

# Função para detectar país pelo código do telefone
def detect_phone_country(phone_number):
    if not phone_number:
        return "BR"
    
    # Remover caracteres não numéricos
    clean_phone = re.sub(r'\D', '', str(phone_number))
    
    if not clean_phone:
        return "BR"
    
    # Detectar país pelo código
    if clean_phone.startswith('1') and len(clean_phone) == 11:
        return "US"
    elif clean_phone.startswith('54') and len(clean_phone) >= 10:
        return "AR"
    elif clean_phone.startswith('351') and len(clean_phone) >= 9:
        return "PT"
    elif clean_phone.startswith('34') and len(clean_phone) >= 9:
        return "ES"
    elif clean_phone.startswith('52') and len(clean_phone) >= 10:
        return "MX"
    elif len(clean_phone) >= 10 and len(clean_phone) <= 11:
        return "BR"
    else:
        return "OTHER"

# Função para limpar e formatar telefone
def clean_phone(phone_str):
    if not phone_str:
        return None
    
    # Remover tudo que não é número
    clean = re.sub(r'\D', '', str(phone_str))
    
    if len(clean) < 8:
        return None
    
    # Para números brasileiros, garantir formato correto
    if len(clean) == 10:  # Fixo sem DDD
        clean = '11' + clean
    elif len(clean) == 11 and not clean[2] == '9':  # Celular antigo
        clean = clean[:2] + '9' + clean[2:]
    
    return clean[:15]  # Limite máximo

# Função para limpar email
def clean_email(email_str):
    if not email_str or '@' not in str(email_str):
        return None
    
    email = str(email_str).strip().lower()
    if re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
        return email[:320]
    return None

# Função para mapear colunas do CSV
def map_csv_column(column_name, value):
    if pd.isna(value) or not str(value).strip():
        return None, None
    
    col_lower = str(column_name).lower().strip()
    val_str = str(value).strip()
    
    # Mapeamento de colunas
    column_mappings = {
        'nome_do_contato': ['nome', 'name', 'contato', 'contact', 'cliente', 'client', 'pessoa'],
        'primeiro_nome': ['primeiro', 'first', 'fname', 'prenome'],
        'razao_social': ['razao', 'razão', 'empresa', 'company', 'corp', 'corporation'],
        'nome_da_empresa': ['empresa', 'company', 'firm', 'business'],
        'telefone1': ['telefone', 'phone', 'tel', 'fone', 'celular', 'cel', 'mobile'],
        'telefone2': ['telefone2', 'phone2', 'tel2', 'fone2'],
        'telefone3': ['telefone3', 'phone3', 'tel3', 'fone3'],
        'email1': ['email', 'mail', 'e-mail', '@'],
        'email2': ['email2', 'mail2', 'e-mail2'],
        'cidade': ['cidade', 'city', 'municipio', 'município'],
        'estado': ['estado', 'uf', 'state', 'provincia'],
        'cep': ['cep', 'zip', 'postal', 'codigo'],
        'cnpj_ou_cpf': ['cpf', 'cnpj', 'documento', 'doc', 'tax'],
        'endereco': ['endereco', 'endereço', 'address', 'addr', 'rua']
    }
    
    # Encontrar a coluna correspondente
    for field, keywords in column_mappings.items():
        if any(keyword in col_lower for keyword in keywords):
            if field in ['telefone1', 'telefone2', 'telefone3']:
                return field, clean_phone(val_str)
            elif field in ['email1', 'email2']:
                return field, clean_email(val_str)
            elif field == 'estado':
                state = val_str.upper()[:2]
                return field, state if re.match(r'^[A-Z]{2}$', state) else None
            elif field == 'cep':
                cep = re.sub(r'\D', '', val_str)
                return field, cep[:8] if len(cep) >= 5 else None
            elif field == 'cnpj_ou_cpf':
                doc = re.sub(r'\D', '', val_str)
                return field, doc[:14] if len(doc) >= 11 else None
            else:
                return field, val_str[:255] if field != 'endereco' else val_str[:1000]
    
    return None, None

# Função robusta para processar CSV
def process_csv_robust(file_path, max_records=MAX_RECORDS_PER_IMPORT):
    """
    Função para processar CSV de forma mais robusta
    """
    contacts_data = []
    
    try:
        # Detectar encoding
        with open(file_path, 'rb') as f:
            raw_data = f.read()
            detected = chardet.detect(raw_data)
            encoding = detected.get('encoding', 'utf-8')
        
        logger.info(f"Encoding detectado: {encoding}")
        
        # Tentar diferentes separadores
        separators = [',', ';', '\t', '|']
        
        for sep in separators:
            try:
                # Ler com pandas primeiro
                df = pd.read_csv(
                    file_path,
                    encoding=encoding,
                    sep=sep,
                    dtype=str,
                    na_values=['', 'NULL', 'null', 'None', 'none'],
                    keep_default_na=False,
                    nrows=max_records,
                    error_bad_lines=False,
                    warn_bad_lines=False,
                    on_bad_lines='skip'
                )
                
                if len(df.columns) > 1:
                    logger.info(f"Separador '{sep}' funcionou. Colunas: {len(df.columns)}")
                    break
                    
            except Exception as e:
                logger.warning(f"Erro com separador '{sep}': {e}")
                continue
        else:
            # Se pandas falhar, tentar linha por linha
            logger.info("Processando linha por linha...")
            
            with open(file_path, 'r', encoding=encoding, errors='ignore') as f:
                lines = f.readlines()
                
                if not lines:
                    raise ValueError("Arquivo vazio")
                
                # Pegar cabeçalho
                header_line = lines[0].strip()
                headers = None
                
                for sep in separators:
                    test_headers = header_line.split(sep)
                    if len(test_headers) > 1:
                        headers = [h.strip().strip('"').strip("'") for h in test_headers]
                        break
                
                if not headers:
                    headers = ['nome_do_contato', 'telefone1', 'email1']  # Default
                
                logger.info(f"Cabeçalhos detectados: {headers}")
                
                # Processar dados linha por linha
                for i, line in enumerate(lines[1:max_records + 1]):
                    if not line.strip():
                        continue
                        
                    try:
                        # Usar csv.reader para melhor parsing
                        reader = csv.reader([line.strip()], delimiter=sep)
                        row_data = next(reader)
                        
                        contact_data = {}
                        
                        for j, value in enumerate(row_data):
                            if j < len(headers):
                                field, clean_value = map_csv_column(headers[j], value)
                                if field and clean_value:
                                    contact_data[field] = clean_value
                        
                        # Detectar país do telefone
                        if 'telefone1' in contact_data:
                            contact_data['pais_telefone1'] = detect_phone_country(contact_data['telefone1'])
                        if 'telefone2' in contact_data:
                            contact_data['pais_telefone2'] = detect_phone_country(contact_data['telefone2'])
                        if 'telefone3' in contact_data:
                            contact_data['pais_telefone3'] = detect_phone_country(contact_data['telefone3'])
                        
                        # Só adicionar se tiver nome ou empresa
                        if contact_data.get('nome_do_contato') or contact_data.get('razao_social'):
                            contacts_data.append(contact_data)
                            
                    except Exception as e:
                        logger.warning(f"Erro na linha {i+2}: {e}")
                        continue
                
                return contacts_data
        
        # Processar DataFrame do pandas
        logger.info(f"Processando {len(df)} linhas do CSV")
        
        for idx, row in df.iterrows():
            if idx >= max_records:
                break
                
            contact_data = {}
            
            # Mapear todas as colunas
            for col in df.columns:
                field, clean_value = map_csv_column(col, row[col])
                if field and clean_value:
                    contact_data[field] = clean_value
            
            # Se não conseguiu mapear por nome, tentar por posição
            if not contact_data.get('nome_do_contato') and not contact_data.get('razao_social'):
                cols = df.columns.tolist()
                if len(cols) > 0 and pd.notna(row[cols[0]]):
                    contact_data['nome_do_contato'] = str(row[cols[0]])[:255]
                if len(cols) > 1 and pd.notna(row[cols[1]]):
                    if not contact_data.get('nome_do_contato'):
                        contact_data['nome_do_contato'] = str(row[cols[1]])[:255]
                    else:
                        contact_data['razao_social'] = str(row[cols[1]])[:255]
            
            # Detectar país dos telefones automaticamente
            for phone_field in ['telefone1', 'telefone2', 'telefone3']:
                if contact_data.get(phone_field):
                    country_field = f'pais_{phone_field}'
                    contact_data[country_field] = detect_phone_country(contact_data[phone_field])
            
            # Só adicionar se tiver dados mínimos
            if contact_data.get('nome_do_contato') or contact_data.get('razao_social'):
                contacts_data.append(contact_data)
        
        logger.info(f"Processados {len(contacts_data)} contatos válidos")
        return contacts_data
        
    except Exception as e:
        logger.error(f"Erro no processamento do CSV: {e}")
        raise HTTPException(400, f"Erro ao processar arquivo: {str(e)}")

# Rotas da API
@app.get("/")
async def root():
    """Página principal com interface integrada"""
    try:
        with open("templates/index.html", "r", encoding="utf-8") as f:
            html_content = f.read()
            # Injetar a URL da API no HTML
            html_content = html_content.replace('window.location.origin', f'"{os.getenv("API_URL", "")}"')
            return HTMLResponse(content=html_content)
    except FileNotFoundError:
        return HTMLResponse("""
        <h1>Sistema de Contatos v2.1.0</h1>
        <p>Interface não encontrada. Acesse <a href="/docs">/docs</a> para a API.</p>
        <p>Health check: <a href="/health">/health</a></p>
        """)

@app.get("/health")
async def health_check():
    """Health check do sistema"""
    with next(get_db()) as db:
        total_contacts = db.query(func.count(Contato.id)).scalar()
    
    return {
        "status": "healthy",
        "version": "2.1.0",
        "total_contacts": total_contacts,
        "max_import": MAX_RECORDS_PER_IMPORT,
        "timestamp": datetime.now().isoformat()
    }

@app.post("/api/upload")
async def upload_arquivo(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Upload e processamento de arquivos CSV/Excel"""
    
    # Validações
    if not file.filename:
        raise HTTPException(400, "Nome do arquivo é obrigatório")
    
    allowed_extensions = ['.csv', '.xlsx', '.xls']
    file_ext = Path(file.filename).suffix.lower()
    
    if file_ext not in allowed_extensions:
        raise HTTPException(400, f"Formato não suportado. Use: {', '.join(allowed_extensions)}")
    
    # Ler arquivo
    contents = await file.read()
    
    if len(contents) > MAX_UPLOAD_SIZE:
        raise HTTPException(400, f"Arquivo muito grande. Máximo: {MAX_UPLOAD_SIZE/1024/1024:.1f}MB")
    
    # Salvar temporariamente
    with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp_file:
        tmp_file.write(contents)
        tmp_path = tmp_file.name
    
    try:
        contacts_data = []
        
        if file_ext == '.csv':
            contacts_data = process_csv_robust(tmp_path)
        else:
            # Processar Excel
            try:
                df = pd.read_excel(tmp_path, nrows=MAX_RECORDS_PER_IMPORT, dtype=str)
                
                for idx, row in df.iterrows():
                    contact_data = {}
                    
                    for col in df.columns:
                        field, clean_value = map_csv_column(col, row[col])
                        if field and clean_value:
                            contact_data[field] = clean_value
                    
                    # Detectar país dos telefones
                    for phone_field in ['telefone1', 'telefone2', 'telefone3']:
                        if contact_data.get(phone_field):
                            country_field = f'pais_{phone_field}'
                            contact_data[country_field] = detect_phone_country(contact_data[phone_field])
                    
                    if contact_data.get('nome_do_contato') or contact_data.get('razao_social'):
                        contacts_data.append(contact_data)
                        
            except Exception as e:
                raise HTTPException(400, f"Erro ao processar Excel: {str(e)}")
        
        # Salvar no banco
        created_count = 0
        errors = []
        
        for contact_data in contacts_data:
            try:
                contact = Contato(**contact_data)
                db.add(contact)
                created_count += 1
                
                # Commit a cada 100 registros
                if created_count % 100 == 0:
                    db.commit()
                    logger.info(f"Salvos {created_count} contatos...")
                    
            except Exception as e:
                errors.append(f"Erro ao salvar contato: {str(e)}")
                if len(errors) > 10:
                    break
        
        db.commit()
        
        logger.info(f"Importação concluída: {created_count} contatos criados")
        
        return {
            "message": f"Importação concluída com sucesso!",
            "resultado": {
                "sucesso": created_count,
                "erros": len(errors),
                "detalhes_erros": errors[:5] if errors else [],
                "arquivo": file.filename,
                "total_linhas": len(contacts_data)
            }
        }
        
    finally:
        # Limpar arquivo temporário
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)

@app.get("/api/contatos")
async def listar_contatos(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=1000),
    search: Optional[str] = Query(None),
    estado: Optional[str] = Query(None),
    pais: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Listar contatos com paginação e filtros"""
    
    query = db.query(Contato).filter(Contato.ativo == True)
    
    # Aplicar filtros
    if search:
        search_filter = f"%{search}%"
        query = query.filter(
            or_(
                Contato.nome_do_contato.ilike(search_filter),
                Contato.razao_social.ilike(search_filter),
                Contato.email1.ilike(search_filter),
                Contato.telefone1.ilike(search_filter),
                Contato.cidade.ilike(search_filter)
            )
        )
    
    if estado:
        query = query.filter(Contato.estado == estado)
    
    if pais:
        query = query.filter(Contato.pais_telefone1 == pais)
    
    # Total de registros
    total = query.count()
    
    # Paginação
    offset = (page - 1) * per_page
    contatos = query.offset(offset).limit(per_page).all()
    
    return {
        "contatos": [c.to_dict() for c in contatos],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": (total + per_page - 1) // per_page
        }
    }

@app.post("/api/contatos")
async def criar_contato(
    contato_data: ContatoBase,
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Criar novo contato"""
    
    # Limpar dados
    data = contato_data.dict(exclude_none=True)
    
    # Limpar telefones
    for phone_field in ['telefone1', 'telefone2', 'telefone3']:
        if data.get(phone_field):
            data[phone_field] = clean_phone(data[phone_field])
            
            # Detectar país
            country_field = f'pais_{phone_field}'
            if not data.get(country_field):
                data[country_field] = detect_phone_country(data[phone_field])
    
    # Limpar emails
    for email_field in ['email1', 'email2']:
        if data.get(email_field):
            data[email_field] = clean_email(data[email_field])
    
    # Criar contato
    contato = Contato(**data)
    db.add(contato)
    db.commit()
    db.refresh(contato)
    
    return {
        "message": "Contato criado com sucesso",
        "contato": contato.to_dict()
    }

@app.put("/api/contatos/{contato_id}")
async def atualizar_contato(
    contato_id: int,
    contato_data: ContatoBase,
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Atualizar contato existente"""
    
    contato = db.query(Contato).filter(Contato.id == contato_id, Contato.ativo == True).first()
    if not contato:
        raise HTTPException(404, "Contato não encontrado")
    
    # Atualizar dados
    data = contato_data.dict(exclude_none=True)
    
    for field, value in data.items():
        if hasattr(contato, field):
            setattr(contato, field, value)
    
    contato.updated_at = func.now()
    db.commit()
    
    return {
        "message": "Contato atualizado com sucesso",
        "contato": contato.to_dict()
    }

@app.delete("/api/contatos/{contato_id}")
async def deletar_contato(
    contato_id: int,
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Deletar contato (soft delete)"""
    
    contato = db.query(Contato).filter(Contato.id == contato_id).first()
    if not contato:
        raise HTTPException(404, "Contato não encontrado")
    
    contato.ativo = False
    contato.updated_at = func.now()
    db.commit()
    
    return {"message": "Contato deletado com sucesso"}

@app.get("/api/export/csv")
async def export_csv(
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Exportar contatos em CSV"""
    
    contatos = db.query(Contato).filter(Contato.ativo == True).all()
    
    # Preparar dados para export
    data = []
    for c in contatos:
        data.append({
            'ID': c.id,
            'Nome do Contato': c.nome_do_contato,
            'Primeiro Nome': c.primeiro_nome,
            'Razão Social': c.razao_social,
            'Nome da Empresa': c.nome_da_empresa,
            'Telefone 1': c.telefone1,
            'País Telefone 1': c.pais_telefone1,
            'Telefone 2': c.telefone2,
            'País Telefone 2': c.pais_telefone2,
            'Telefone 3': c.telefone3,
            'País Telefone 3': c.pais_telefone3,
            'Email 1': c.email1,
            'Email 2': c.email2,
            'Cidade': c.cidade,
            'Estado': c.estado,
            'CEP': c.cep,
            'CPF/CNPJ': c.cnpj_ou_cpf,
            'Endereço': c.endereco,
            'Data Cadastro': c.created_at.strftime('%Y-%m-%d %H:%M:%S') if c.created_at else '',
            'Ativo': 'Sim' if c.ativo else 'Não'
        })
    
    # Criar CSV
    df = pd.DataFrame(data)
    filename = f"contatos_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    filepath = Path("exports") / filename
    
    df.to_csv(filepath, index=False, encoding='utf-8-sig')
    
    return FileResponse(
        path=filepath,
        filename=filename,
        media_type='text/csv'
    )

@app.get("/api/estatisticas")
async def obter_estatisticas(
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Obter estatísticas do sistema"""
    
    # Estatísticas básicas
    total = db.query(func.count(Contato.id)).filter(Contato.ativo == True).scalar()
    com_telefone = db.query(func.count(Contato.id)).filter(
        Contato.ativo == True,
        Contato.telefone1.isnot(None)
    ).scalar()
    com_email = db.query(func.count(Contato.id)).filter(
        Contato.ativo == True,
        Contato.email1.isnot(None)
    ).scalar()
    empresas = db.query(func.count(Contato.id)).filter(
        Contato.ativo == True,
        Contato.razao_social.isnot(None)
    ).scalar()
    
    # Distribuição por estado
    estados = db.query(
        Contato.estado,
        func.count(Contato.id).label('count')
    ).filter(
        Contato.ativo == True,
        Contato.estado.isnot(None)
    ).group_by(Contato.estado).all()
    
    # Distribuição por país (telefone)
    paises = db.query(
        Contato.pais_telefone1,
        func.count(Contato.id).label('count')
    ).filter(
        Contato.ativo == True,
        Contato.pais_telefone1.isnot(None)
    ).group_by(Contato.pais_telefone1).all()
    
    # Top cidades
    cidades = db.query(
        Contato.cidade,
        func.count(Contato.id).label('count')
    ).filter(
        Contato.ativo == True,
        Contato.cidade.isnot(None)
    ).group_by(Contato.cidade).order_by(func.count(Contato.id).desc()).limit(10).all()
    
    return {
        "estatisticas": {
            "total_contatos": total,
            "com_telefone": com_telefone,
            "com_email": com_email,
            "empresas": empresas,
            "limite_importacao": MAX_RECORDS_PER_IMPORT,
            "distribuicao_estados": {estado: count for estado, count in estados},
            "distribuicao_paises": {pais: count for pais, count in paises},
            "top_cidades": {cidade: count for cidade, count in cidades}
        }
    }

@app.get("/api/relatorios/dashboard")
async def relatorio_dashboard(
    db: Session = Depends(get_db),
    current_user: str = Depends(get_current_user)
):
    """Dados para dashboard de relatórios"""
    
    # Contatos cadastrados por mês (últimos 12 meses)
    from datetime import datetime, timedelta
    from sqlalchemy import extract
    
    doze_meses_atras = datetime.now() - timedelta(days=365)
    
    cadastros_mensais = db.query(
        extract('year', Contato.created_at).label('ano'),
        extract('month', Contato.created_at).label('mes'),
        func.count(Contato.id).label('count')
    ).filter(
        Contato.ativo == True,
        Contato.created_at >= doze_meses_atras
    ).group_by(
        extract('year', Contato.created_at),
        extract('month', Contato.created_at)
    ).order_by('ano', 'mes').all()
    
    # Taxa de preenchimento de campos
    campos_preenchimento = {
        'nome_do_contato': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.nome_do_contato.isnot(None)
        ).scalar(),
        'telefone1': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.telefone1.isnot(None)
        ).scalar(),
        'email1': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.email1.isnot(None)
        ).scalar(),
        'endereco': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.endereco.isnot(None)
        ).scalar(),
        'cnpj_ou_cpf': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.cnpj_ou_cpf.isnot(None)
        ).scalar(),
        'razao_social': db.query(func.count(Contato.id)).filter(
            Contato.ativo == True, Contato.razao_social.isnot(None)
        ).scalar()
    }
    
    total_contatos = db.query(func.count(Contato.id)).filter(Contato.ativo == True).scalar()
    
    return {
        "cadastros_mensais": [
            {
                "periodo": f"{int(ano)}-{int(mes):02d}",
                "total": count
            }
            for ano, mes, count in cadastros_mensais
        ],
        "preenchimento_campos": {
            campo: {
                "total": count,
                "percentual": round((count / total_contatos * 100) if total_contatos > 0 else 0, 1)
            }
            for campo, count in campos_preenchimento.items()
        },
        "total_contatos": total_contatos
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)