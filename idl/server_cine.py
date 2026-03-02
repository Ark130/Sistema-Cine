"""
server_cine.py  —  Servidor CORBA del sistema de cine (omniORB + MongoDB)

Compilar el IDL antes de ejecutar (desde la carpeta idl/):
    omniidl -bpython -C . cine.idl

Ejecutar desde la carpeta idl/:
    python server_cine.py
"""

import os
import sys
import signal
from datetime import datetime, date, timedelta

from dotenv import load_dotenv
from pymongo import MongoClient
from omniORB import CORBA

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import CineApp
import CineApp__POA

load_dotenv(dotenv_path=os.path.join(HERE, ".env"))

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB  = os.getenv("MONGO_DB",  "cine_db")
IOR_FILE  = os.path.join(HERE, os.getenv("IOR_FILE_CINE", "CineService.ior"))

HORA_APERTURA = 10
HORA_CIERRE   = 22

# ── Utilidades ─────────────────────────────────────────────────────────────────

def next_id(db, collection: str) -> int:
    result = db.counters.find_one_and_update(
        {"_id": collection},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    return result["seq"]


def semana_actual():
    hoy    = date.today()
    lunes  = hoy - timedelta(days=hoy.weekday())
    domingo = lunes + timedelta(days=6)
    return lunes, domingo


def validar_funcion(fecha_str: str, hora_str: str):
    try:
        fecha = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        hora  = datetime.strptime(hora_str,  "%H:%M").time()
    except ValueError as e:
        raise CineApp.InvalidData(f"Formato de fecha/hora inválido: {e}")

    lunes, domingo = semana_actual()
    if not (lunes <= fecha <= domingo):
        raise CineApp.InvalidData(
            f"La función debe estar en la semana actual ({lunes} – {domingo})."
        )

    ahora = datetime.now()
    funcion_dt = datetime.combine(fecha, hora)
    if funcion_dt <= ahora:
        raise CineApp.InvalidData("No se puede crear una función en fecha/hora pasada.")

    if hora.hour < HORA_APERTURA or hora.hour >= HORA_CIERRE:
        raise CineApp.InvalidData(
            f"El horario del cine es de {HORA_APERTURA:02d}:00 a {HORA_CIERRE:02d}:00."
        )


# ── Implementación CORBA ────────────────────────────────────────────────────────

class CineServiceImpl(CineApp__POA.CineService):

    def __init__(self, db):
        self.db        = db
        self.peliculas = db.peliculas
        self.salas     = db.salas
        self.funciones = db.funciones
        self.boletos   = db.boletos

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _doc_to_pelicula(self, d):
        return CineApp.Pelicula(
            id=d["_id"], titulo=d["titulo"], genero=d["genero"],
            duracion_min=d["duracion_min"], clasificacion=d["clasificacion"],
            descripcion=d.get("descripcion", ""), activa=d.get("activa", True),
        )

    def _doc_to_sala(self, d):
        return CineApp.Sala(
            id=d["_id"], numero=d["numero"], tipo=d["tipo"],
            filas=d["filas"], columnas=d["columnas"], activa=d.get("activa", True),
        )

    def _doc_to_funcion(self, d):
        return CineApp.Funcion(
            id=d["_id"], pelicula_id=d["pelicula_id"], sala_id=d["sala_id"],
            pelicula_titulo=d.get("pelicula_titulo", ""),
            sala_nombre=d.get("sala_nombre", ""),
            fecha=d["fecha"], hora_inicio=d["hora_inicio"],
            precio=d["precio"], activa=d.get("activa", True),
        )

    def _doc_to_boleto(self, d):
        return CineApp.Boleto(
            id=d["_id"], funcion_id=d["funcion_id"],
            fila=d["fila"], columna=d["columna"], estado=d["estado"],
        )

    # ── Películas ─────────────────────────────────────────────────────────────

    def crearPelicula(self, titulo, genero, duracion_min, clasificacion, descripcion):
        if not titulo.strip():
            raise CineApp.InvalidData("El título no puede estar vacío.")
        nid = next_id(self.db, "peliculas")
        self.peliculas.insert_one({
            "_id": nid, "titulo": titulo, "genero": genero,
            "duracion_min": duracion_min, "clasificacion": clasificacion,
            "descripcion": descripcion, "activa": True,
        })
        return nid

    def obtenerPelicula(self, id):
        d = self.peliculas.find_one({"_id": id})
        if not d: raise CineApp.NotFound(f"Película {id} no encontrada.")
        return self._doc_to_pelicula(d)

    def listarPeliculas(self):
        return [self._doc_to_pelicula(d) for d in self.peliculas.find().sort("_id", 1)]

    def actualizarPelicula(self, id, titulo, genero, duracion_min, clasificacion, descripcion, activa):
        r = self.peliculas.update_one({"_id": id}, {"$set": {
            "titulo": titulo, "genero": genero, "duracion_min": duracion_min,
            "clasificacion": clasificacion, "descripcion": descripcion, "activa": activa,
        }})
        if r.matched_count == 0: raise CineApp.NotFound(f"Película {id} no encontrada.")

    def eliminarPelicula(self, id):
        if self.peliculas.delete_one({"_id": id}).deleted_count == 0:
            raise CineApp.NotFound(f"Película {id} no encontrada.")
        # Eliminar en cascada: funciones y sus boletos
        funciones = list(self.funciones.find({"pelicula_id": id}, {"_id": 1}))
        funcion_ids = [f["_id"] for f in funciones]
        if funcion_ids:
            self.boletos.delete_many({"funcion_id": {"$in": funcion_ids}})
            self.funciones.delete_many({"pelicula_id": id})

    # ── Salas ─────────────────────────────────────────────────────────────────

    def crearSala(self, numero, tipo, filas, columnas):
        if numero < 1:
            raise CineApp.InvalidData("El número de sala debe ser mayor a 0.")
        if not tipo.strip():
            raise CineApp.InvalidData("El tipo de sala no puede estar vacío.")
        if filas < 1 or columnas < 1:
            raise CineApp.InvalidData("Filas/columnas deben ser > 0.")
        if self.salas.find_one({"numero": numero}):
            raise CineApp.InvalidData(f"Ya existe una sala con el número {numero}.")
        nombre = f"Sala {numero} — {tipo}"
        nid = next_id(self.db, "salas")
        self.salas.insert_one({
            "_id": nid, "numero": numero, "tipo": tipo,
            "nombre": nombre, "filas": filas, "columnas": columnas, "activa": True,
        })
        return nid

    def obtenerSala(self, id):
        d = self.salas.find_one({"_id": id})
        if not d: raise CineApp.NotFound(f"Sala {id} no encontrada.")
        return self._doc_to_sala(d)

    def listarSalas(self):
        return [self._doc_to_sala(d) for d in self.salas.find().sort("_id", 1)]

    def actualizarSala(self, id, numero, tipo, filas, columnas, activa):
        if self.salas.find_one({"numero": numero, "_id": {"$ne": id}}):
            raise CineApp.InvalidData(f"Ya existe otra sala con el número {numero}.")
        nombre = f"Sala {numero} — {tipo}"
        r = self.salas.update_one({"_id": id}, {"$set": {
            "numero": numero, "tipo": tipo, "nombre": nombre,
            "filas": filas, "columnas": columnas, "activa": activa,
        }})
        if r.matched_count == 0:
            raise CineApp.NotFound(f"Sala {id} no encontrada.")

    def eliminarSala(self, id):
        if self.salas.delete_one({"_id": id}).deleted_count == 0:
            raise CineApp.NotFound(f"Sala {id} no encontrada.")
        # Eliminar en cascada: funciones y sus boletos
        funciones = list(self.funciones.find({"sala_id": id}, {"_id": 1}))
        funcion_ids = [f["_id"] for f in funciones]
        if funcion_ids:
            self.boletos.delete_many({"funcion_id": {"$in": funcion_ids}})
            self.funciones.delete_many({"sala_id": id})

    # ── Funciones ──────────────────────────────────────────────────────────────

    def crearFuncion(self, pelicula_id, sala_id, fecha, hora_inicio, precio):
        peli = self.peliculas.find_one({"_id": pelicula_id})
        if not peli: raise CineApp.NotFound(f"Película {pelicula_id} no encontrada.")
        sala = self.salas.find_one({"_id": sala_id})
        if not sala: raise CineApp.NotFound(f"Sala {sala_id} no encontrada.")

        validar_funcion(fecha, hora_inicio)

        overlap = self.funciones.find_one({
            "sala_id": sala_id, "fecha": fecha,
            "hora_inicio": hora_inicio, "activa": True,
        })
        if overlap:
            raise CineApp.InvalidData(
                f"Ya existe una función en '{sala['nombre']}' a las {hora_inicio} el {fecha}."
            )

        nid = next_id(self.db, "funciones")
        self.funciones.insert_one({
            "_id": nid, "pelicula_id": pelicula_id, "sala_id": sala_id,
            "pelicula_titulo": peli["titulo"], "sala_nombre": sala["nombre"],
            "fecha": fecha, "hora_inicio": hora_inicio,
            "precio": precio, "activa": True,
        })
        return nid

    def obtenerFuncion(self, id):
        d = self.funciones.find_one({"_id": id})
        if not d: raise CineApp.NotFound(f"Función {id} no encontrada.")
        return self._doc_to_funcion(d)

    def listarFunciones(self):
        return [self._doc_to_funcion(d) for d in
                self.funciones.find({"activa": True}).sort([("fecha", 1), ("hora_inicio", 1)])]

    def listarFuncionesPorDia(self, fecha):
        return [self._doc_to_funcion(d) for d in
                self.funciones.find({"fecha": fecha, "activa": True}).sort("hora_inicio", 1)]

    def eliminarFuncion(self, id):
        if self.funciones.delete_one({"_id": id}).deleted_count == 0:
            raise CineApp.NotFound(f"Función {id} no encontrada.")
        self.boletos.delete_many({"funcion_id": id})

    # ── Boletos ────────────────────────────────────────────────────────────────

    def generarBoletos(self, funcion_id):
        funcion = self.funciones.find_one({"_id": funcion_id})
        if not funcion: raise CineApp.NotFound(f"Función {funcion_id} no encontrada.")
        if self.boletos.count_documents({"funcion_id": funcion_id}) > 0:
            raise CineApp.InvalidData(f"Los boletos de la función {funcion_id} ya fueron generados.")
        sala = self.salas.find_one({"_id": funcion["sala_id"]})
        if not sala: raise CineApp.NotFound(f"Sala {funcion['sala_id']} no encontrada.")

        letras = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        creados = []
        for i in range(sala["filas"]):
            fila_letra = letras[i % len(letras)]
            for col in range(1, sala["columnas"] + 1):
                bid = next_id(self.db, "boletos")
                doc = {"_id": bid, "funcion_id": funcion_id,
                       "fila": fila_letra, "columna": col, "estado": "disponible"}
                self.boletos.insert_one(doc)
                creados.append(self._doc_to_boleto(doc))
        return creados

    def listarBoletosPorFuncion(self, funcion_id):
        if not self.funciones.find_one({"_id": funcion_id}):
            raise CineApp.NotFound(f"Función {funcion_id} no encontrada.")
        return [self._doc_to_boleto(d) for d in
                self.boletos.find({"funcion_id": funcion_id}).sort([("fila", 1), ("columna", 1)])]

    def venderBoleto(self, boleto_id):
        boleto = self.boletos.find_one({"_id": boleto_id})
        if not boleto: raise CineApp.NotFound(f"Boleto {boleto_id} no encontrado.")
        if boleto["estado"] != "disponible":
            raise CineApp.InvalidData(f"El boleto {boleto_id} ya fue vendido.")
        self.boletos.update_one({"_id": boleto_id}, {"$set": {"estado": "vendido"}})


# ── Arranque ───────────────────────────────────────────────────────────────────

def main():
    client = MongoClient(MONGO_URI)
    db     = client[MONGO_DB]
    print(f"Conectado a MongoDB: {MONGO_URI} / {MONGO_DB}")

    orb_args = sys.argv + ["-ORBnativeCharCodeSet", "UTF-8"]
    orb = CORBA.ORB_init(orb_args, CORBA.ORB_ID)
    poa = orb.resolve_initial_references("RootPOA")

    impl    = CineServiceImpl(db)
    obj_ref = impl._this()
    poa._get_the_POAManager().activate()

    ior = orb.object_to_string(obj_ref)
    with open(IOR_FILE, "w") as f:
        f.write(ior)
    print(f"IOR guardado en: {IOR_FILE}")
    print("Servidor CineService en ejecución... (Ctrl+C para detener)")

    def _shutdown(sig, frame):
        print("\nDeteniendo servidor...")
        orb.shutdown(False)

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    orb.run()


if __name__ == "__main__":
    main()