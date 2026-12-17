# Sesión 15 — modos de fallo de la contenedorización (fixtures docentes)

Cinco repros mínimas de lo que se rompe al contenedorizar el sistema. Son
artefactos de enseñanza, no código de producción: existen para que el test
`tests/test_failure_modes_s15.py` afirme **las dos mitades** de cada lección:

1. el fixture roto **sigue** conteniendo el defecto;
2. el fichero real del repo **no** lo contiene.

Un fixture que pierde su defecto en silencio no enseña nada, y uno que deriva del
fichero real enseña algo falso.

| Fichero | Lección |
|---|---|
| `01-image-does-not-build.Dockerfile` | El contexto de build: `COPY . .` antes de instalar y rutas escritas para el contexto equivocado |
| `02-wrong-boot-order.yml` | `depends_on` como lista espera la creación, no la disponibilidad |
| `03-localhost-vs-service-name.yml` | Dentro de un contenedor `localhost` es ese contenedor; usa el nombre de servicio |
| `04-ports-leak.yml` | Un `ports:` en el servicio IA borra la frontera de seguridad de toda la sesión |
| `05-token-mismatch.env` | Dos valores distintos del token compartido = 401 en todo (y 500 antes del fix del directo) |

Ninguno requiere Docker, red ni dependencia YAML más allá de lo que trae la suite.
