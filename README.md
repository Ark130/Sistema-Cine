# CineSystem — CORBA + FastAPI + HTML UI

Sistema de gestión de cine local construido sobre la misma arquitectura del proyecto de inventario:
**omniORB (CORBA)** → **MongoDB** → **FastAPI REST** → **UI HTML/JS**

## Estructura del proyecto

```
cine_project/
├── idl/
│   └── cine.idl              # Interfaz CORBA
├── server/
│   └── server_cine.py        # Servidor CORBA (MongoDB)
├── api/
│   └── api_cine.py           # FastAPI REST (puerto 8003)
├── ui/
│   └── index.html            # UI — abre en navegador o sirve desde FastAPI
├── .env
└── README.md
```

## 1. Compilar el IDL

```bash
cd idl/
omniidl -bpython -C . cine.idl
# Genera: CineApp/, CineApp__POA/, cine_idl.py
```

## 2. Arrancar el servidor CORBA

```bash
cd server/
python server_cine.py
# Crea CineService.ior y queda en escucha
```

## 3. Arrancar la API REST

```bash
cd api/
uvicorn api_cine:app --reload --port 8003
```

## 4. Abrir la UI

Opción A — Directamente en el navegador:
```
Abrir ui/index.html en cualquier navegador
(ajusta la URL de la API en Config → http://localhost:8003)
```

Opción B — Servida por FastAPI (recomendado para CORS):
```
http://localhost:8003/
```

---

## Funcionalidades

### Cartelera (usuario)
- Seleccionar día de la semana actual
- Ver funciones disponibles ese día
- Seleccionar asientos visualmente (mapa de sala con filas A–Z y columnas 1–N)
- Selección múltiple de asientos
- Generar diseño de boleto(s) imprimible(s)

### Administración — Películas
- Crear / editar / eliminar películas
- Campos: título, género, duración, clasificación (AA/A/B/B-15/C/D), descripción

### Administración — Salas
- Crear / editar / eliminar salas
- Configurar número de filas (A–Z) y columnas

### Administración — Funciones
- Crear funciones con validaciones:
  - Solo dentro de la semana actual (lunes–domingo)
  - No permite fechas/horas pasadas
  - Horario del cine: 10:00–22:00
  - Sin solapamiento en misma sala/hora
- Eliminar funciones (también borra sus boletos)

### Administración — Boletos
- Generar todos los boletos de una función (una vez por función)
- Ver mapa visual de ocupación de la sala

---

## Variables de entorno (.env)

```
MONGO_URI=mongodb://localhost:27017
MONGO_DB=cine_db
IOR_FILE_CINE=CineService.ior
```

## Por qué HTML/JS en lugar de Streamlit

Streamlit tiene limitaciones importantes para interfaces visuales complejas:
- Re-renders completos al interactuar → lag notable en mapas de asientos
- Sin control real del layout para el diseño de boletos
- Difícil manejar estado de selección múltiple de asientos
- No soporta bien efectos CSS personalizados

La UI HTML/JS puro:
- Control total del diseño sin restricciones
- Comunicación directa con FastAPI via `fetch()`
- Sin proceso adicional — es un archivo estático
- Permite el mapa de asientos interactivo con CSS Grid
- Diseño de boleto imprimible con CSS
