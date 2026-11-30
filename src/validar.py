TIPOS = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def validar(nombre, args, herramientas):

    por_nombre = {h["name"]: h for h in herramientas}

    if nombre not in por_nombre:
        return f"la herramienta \"{nombre}\" no existe. Las disponibles son: {', '.join(por_nombre)}"

    esquema = por_nombre[nombre]["parameters"]
    errores = []

    faltan = [p for p in esquema.get("required", []) if p not in args]
    sobran = [p for p in args if p not in esquema["properties"]]

    if faltan:
        errores.append(f"a {nombre} le faltan argumentos: {', '.join(faltan)}")

    if sobran:
        errores.append(f"{nombre} no admite estos argumentos: {', '.join(sobran)}")

    for clave, valor in args.items():
        tipo = esquema["properties"].get(clave, {}).get("type")
        if tipo in TIPOS and (not isinstance(valor, TIPOS[tipo]) or (tipo != "boolean" and isinstance(valor, bool))):
            errores.append(f"el argumento \"{clave}\" tiene que ser de tipo {tipo}")

    return "; ".join(errores) or None
