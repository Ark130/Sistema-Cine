"""
api_cine.py  —  FastAPI REST que expone el CineService CORBA

Todo en la misma carpeta (idl/):
    api_cine.py, server_cine.py, CineApp/, CineApp__POA/,
    CineService.ior, index.html, cine.idl

Ejecutar desde la carpeta idl/:
    uvicorn api_cine:app --reload --port 8003

Posters: se guardan directamente en MongoDB (sin pasar por CORBA).
No se necesita recompilar el IDL.
"""

import os
import sys
import base64
from typing import List, Optional
from datetime import date, timedelta

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from omniORB import CORBA
from pymongo import MongoClient
from dotenv import load_dotenv

# ── Rutas ─────────────────────────────────────────────────────────────────────
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

load_dotenv(dotenv_path=os.path.join(HERE, ".env"))

import CineApp

IOR_FILE   = os.getenv("IOR_FILE_CINE", os.path.join(HERE, "CineService.ior"))
INDEX_HTML = os.path.join(HERE, "index.html")
MONGO_URI  = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB   = os.getenv("MONGO_DB",  "cine_db")

# Conexión directa a Mongo solo para posters
_mongo_client = MongoClient(MONGO_URI)
_posters_col  = _mongo_client[MONGO_DB]["posters"]   # { _id: pelicula_id, mime: str, data: bytes }

MAX_POSTER_MB = 5

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(title="API Cine — CORBA / MongoDB", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/", include_in_schema=False)
def root():
    if os.path.isfile(INDEX_HTML):
        return FileResponse(INDEX_HTML, media_type="text/html")
    return HTMLResponse("<h2>index.html no encontrado: " + INDEX_HTML + "</h2>", status_code=404)


# ── CORBA ─────────────────────────────────────────────────────────────────────
_orb: Optional[CORBA.ORB] = None
_svc = None


def cine_service():
    global _orb, _svc
    if _svc:
        return _svc
    if _orb is None:
        # -ORBnativeCharCodeSet UTF-8 permite tildes, ñ, comillas, etc.
        orb_args = sys.argv + ["-ORBnativeCharCodeSet", "UTF-8"]
        _orb = CORBA.ORB_init(orb_args, CORBA.ORB_ID)
    if not os.path.isfile(IOR_FILE):
        raise HTTPException(503, detail=f"IOR no encontrado: {IOR_FILE}\n¿Está corriendo server_cine.py?")
    with open(IOR_FILE) as f:
        ior = f.read().strip()
    obj = _orb.string_to_object(ior)
    svc = obj._narrow(CineApp.CineService)
    if svc is None:
        raise HTTPException(503, detail="No se pudo conectar al CineService CORBA.")
    _svc = svc
    return _svc


def handle_corba(e):
    if isinstance(e, CineApp.NotFound):
        raise HTTPException(404, detail=e.message)
    if isinstance(e, CineApp.InvalidData):
        raise HTTPException(422, detail=e.message)
    raise HTTPException(500, detail=str(e))


# ── Modelos ───────────────────────────────────────────────────────────────────
class PeliculaCreate(BaseModel):
    titulo:        str   = Field(min_length=1, max_length=200)
    genero:        str   = "Drama"
    duracion_min:  int   = Field(ge=1)
    clasificacion: str   = "B"
    descripcion:   str   = ""

class PeliculaUpdate(PeliculaCreate):
    activa: bool = True

class SalaCreate(BaseModel):
    numero:   int  = Field(ge=1, le=99)
    tipo:     str  = "Estándar"
    filas:    int  = Field(ge=1, le=26)
    columnas: int  = Field(ge=1, le=30)

class SalaUpdate(SalaCreate):
    activa: bool = True
# ...existing code...
@app.post("/salas", status_code=201)
def crear_sala(body: SalaCreate):
    try:
        nid = cine_service().crearSala(body.numero, body.tipo, body.filas, body.columnas)
        return {"id": nid}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.put("/salas/{id}")
def actualizar_sala(id: int, body: SalaUpdate):
    try:
        cine_service().actualizarSala(id, body.numero, body.tipo, body.filas, body.columnas, body.activa)
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

class FuncionCreate(BaseModel):
    pelicula_id:  int
    sala_id:      int
    fecha:        str
    hora_inicio:  str
    precio:       float = Field(ge=0)

class VentaBoleto(BaseModel):
    boleto_ids: List[int]


# ── Semana ────────────────────────────────────────────────────────────────────
@app.get("/semana")
def semana_actual():
    hoy   = date.today()
    lunes = hoy - timedelta(days=hoy.weekday())
    dias  = [(lunes + timedelta(days=i)).isoformat() for i in range(7)]
    return {"lunes": dias[0], "domingo": dias[6], "dias": dias}


# ── Películas ─────────────────────────────────────────────────────────────────
@app.get("/peliculas")
def listar_peliculas():
    try:
        peliculas = [_p(p) for p in cine_service().listarPeliculas()]
        # Inyectar si tiene poster
        ids_con_poster = {
            doc["_id"] for doc in _posters_col.find({}, {"_id": 1})
        }
        for p in peliculas:
            p["tiene_poster"] = p["id"] in ids_con_poster
        return peliculas
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.post("/peliculas", status_code=201)
def crear_pelicula(body: PeliculaCreate):
    try:
        nid = cine_service().crearPelicula(
            body.titulo, body.genero, body.duracion_min,
            body.clasificacion, body.descripcion)
        return {"id": nid}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.get("/peliculas/{id}")
def obtener_pelicula(id: int):
    try:
        p = _p(cine_service().obtenerPelicula(id))
        p["tiene_poster"] = _posters_col.count_documents({"_id": id}) > 0
        return p
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.put("/peliculas/{id}")
def actualizar_pelicula(id: int, body: PeliculaUpdate):
    try:
        cine_service().actualizarPelicula(
            id, body.titulo, body.genero, body.duracion_min,
            body.clasificacion, body.descripcion, body.activa)
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.delete("/peliculas/{id}")
def eliminar_pelicula(id: int):
    try:
        cine_service().eliminarPelicula(id)
        _posters_col.delete_one({"_id": id})   # limpiar poster si existe
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)


# ── Posters ───────────────────────────────────────────────────────────────────
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}

@app.post("/peliculas/{id}/poster", status_code=200)
async def subir_poster(id: int, file: UploadFile = File(...)):
    """Sube o reemplaza el poster de una película. Máx 5 MB. JPEG / PNG / WebP."""
    # Verificar que la película existe
    try:
        cine_service().obtenerPelicula(id)
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

    if file.content_type not in ALLOWED_MIME:
        raise HTTPException(415, detail=f"Formato no soportado: {file.content_type}. Usa JPEG, PNG o WebP.")

    data = await file.read()
    if len(data) > MAX_POSTER_MB * 1024 * 1024:
        raise HTTPException(413, detail=f"El archivo supera el límite de {MAX_POSTER_MB} MB.")

    _posters_col.replace_one(
        {"_id": id},
        {"_id": id, "mime": file.content_type, "data": data},
        upsert=True,
    )
    return {"ok": True, "pelicula_id": id, "bytes": len(data)}


@app.get("/peliculas/{id}/poster")
def obtener_poster(id: int):
    """Devuelve la imagen del poster directamente (para usar en <img src=...>)."""
    doc = _posters_col.find_one({"_id": id})
    if not doc:
        raise HTTPException(404, detail="Esta película no tiene poster.")
    return Response(content=doc["data"], media_type=doc["mime"])


@app.delete("/peliculas/{id}/poster")
def eliminar_poster(id: int):
    result = _posters_col.delete_one({"_id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, detail="Esta película no tiene poster.")
    return {"ok": True}


# ── Salas ─────────────────────────────────────────────────────────────────────
@app.get("/salas")
def listar_salas():
    try:
        return [_s(s) for s in cine_service().listarSalas()]
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.post("/salas", status_code=201)
def crear_sala(body: SalaCreate):
    try:
        nid = cine_service().crearSala(body.numero, body.tipo, body.filas, body.columnas)
        return {"id": nid}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.get("/salas/{id}")
def obtener_sala(id: int):
    try:
        return _s(cine_service().obtenerSala(id))
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.put("/salas/{id}")
def actualizar_sala(id: int, body: SalaUpdate):
    try:
        cine_service().actualizarSala(id, body.numero, body.tipo, body.filas, body.columnas, body.activa)
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.delete("/salas/{id}")
def eliminar_sala(id: int):
    try:
        cine_service().eliminarSala(id)
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)


# ── Funciones ─────────────────────────────────────────────────────────────────
@app.get("/funciones")
def listar_funciones():
    try:
        return [_f(f) for f in cine_service().listarFunciones()]
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.get("/funciones/dia/{fecha}")
def funciones_por_dia(fecha: str):
    try:
        return [_f(f) for f in cine_service().listarFuncionesPorDia(fecha)]
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.post("/funciones", status_code=201)
def crear_funcion(body: FuncionCreate):
    try:
        nid = cine_service().crearFuncion(
            body.pelicula_id, body.sala_id,
            body.fecha, body.hora_inicio, body.precio)
        return {"id": nid}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.get("/funciones/{id}")
def obtener_funcion(id: int):
    try:
        return _f(cine_service().obtenerFuncion(id))
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.delete("/funciones/{id}")
def eliminar_funcion(id: int):
    try:
        cine_service().eliminarFuncion(id)
        return {"ok": True}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)


# ── Boletos ───────────────────────────────────────────────────────────────────
@app.post("/boletos/generar/{funcion_id}", status_code=201)
def generar_boletos(funcion_id: int):
    try:
        boletos = cine_service().generarBoletos(funcion_id)
        return {"generados": len(boletos), "boletos": [_b(b) for b in boletos]}
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.get("/boletos/funcion/{funcion_id}")
def boletos_por_funcion(funcion_id: int):
    try:
        return [_b(b) for b in cine_service().listarBoletosPorFuncion(funcion_id)]
    except (CineApp.NotFound, CineApp.InvalidData) as e:
        handle_corba(e)

@app.post("/boletos/vender")
def vender_boletos(body: VentaBoleto):
    svc = cine_service()
    resultados = []
    for bid in body.boleto_ids:
        try:
            svc.venderBoleto(bid)
            resultados.append({"id": bid, "ok": True})
        except (CineApp.NotFound, CineApp.InvalidData) as e:
            resultados.append({"id": bid, "ok": False, "error": e.message})
    return resultados


# ── Serializers ───────────────────────────────────────────────────────────────
def _p(p): return {"id":p.id,"titulo":p.titulo,"genero":p.genero,"duracion_min":p.duracion_min,"clasificacion":p.clasificacion,"descripcion":p.descripcion,"activa":p.activa}
def _s(s):
    return {
        "id": s.id, "numero": s.numero, "tipo": s.tipo,
        "nombre": f"Sala {s.numero} — {s.tipo}",
        "filas": s.filas, "columnas": s.columnas, "activa": s.activa
    }
def _f(f): return {"id":f.id,"pelicula_id":f.pelicula_id,"sala_id":f.sala_id,"pelicula_titulo":f.pelicula_titulo,"sala_nombre":f.sala_nombre,"fecha":f.fecha,"hora_inicio":f.hora_inicio,"precio":f.precio,"activa":f.activa}
def _b(b): return {"id":b.id,"funcion_id":b.funcion_id,"fila":b.fila,"columna":b.columna,"estado":b.estado}