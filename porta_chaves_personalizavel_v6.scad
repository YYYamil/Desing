/*
 PORTA-CHAVES PERSONALIZÁVEL V6 — argola LIGADA ao nome
 Estilo: letras cursivas em relevo sobre base com contorno.
 A argola e a ponte de ligação pertencem à MESMA geometria da base.
*/

// [Modo de utilização]
modo = "Individual"; // [Individual, Lote]

// [Personalização individual]
nome = "Dinis";
fonte = "Z003:style=Medium Italic"; // font

tamanho_letras = 17; // [10:1:28]
// Fator de escala uniforme do texto (X e Y juntos). Mantém a proporção das letras.
escala_texto = 1.0; // [0.5:0.05:2.5]
simbolo = "Nenhum"; // [Nenhum, Coracao, Estrela, Flor]

// [Opções do lote — deixa os campos sem uso vazios]
nome_01 = "Alice";
nome_02 = "Bento";
nome_03 = "Laura";
nome_04 = "Miguel";
nome_05 = "Helena";
nome_06 = "Theo";

// [Dimensões]
comprimento_maximo = 72; // [45:1:100]
contorno_base = 2.2; // [1.2:0.2:3.5]
espessura_base = 2.0; // [1:0.2:3]
altura_letras = 1.0; // [0.6:0.2:2]
// 1.0 = espaçamento normal. A folga extra abaixo soma uma separação fixa em mm.
espacamento = 1.0; // [0.65:0.02:1.45]
// Folga fixa adicional entre caracteres, em mm (mantém o contorno da base).
separacion_letras_mm = 0.6; // [0:0.1:2]

// [Argola integrada]
raio_exterior_argola = 4.8; // [4:0.2:6.5]
diametro_furo = 4.2; // [3:0.2:5.5]
// Ponte larga o suficiente para se fundir com o primeiro carácter.
raio_ponte = 2.5; // [1.8:0.1:3.5]

// Cores de pré-visualização; atribui os filamentos no slicer.
cor_base = [0.91, 0.16, 0.47];
cor_letras = [1, 1, 1];

$fn = 64;

function tamanho_letras_efetivo() = tamanho_letras * escala_texto;
// Converte a folga fixa (mm) em multiplicador de spacing usado pelo OpenSCAD.
function espacamento_efetivo() = espacamento + separacion_letras_mm / max(1, tamanho_letras_efetivo() * 0.68);
function largura_aprox(txt) = max(1, len(txt) * tamanho_letras_efetivo() * 0.68 * espacamento_efetivo());
function escala_txt(txt) = min(1, comprimento_maximo / largura_aprox(txt));
function largura_final(txt) = largura_aprox(txt) * escala_txt(txt);

// O centro do furo fica perto da primeira letra (não numa aba separada).
centro_argola_x = -2.0;

module estrela_2d(r_ext=3.1, r_int=1.45) {
    polygon(points=[for (i=[0:9])
        let(a=90+i*36, r=(i%2==0)?r_ext:r_int)
        [r*cos(a), r*sin(a)]]);
}

module coracao_2d(t=2.8) {
    union() {
        translate([-t*0.42, t*0.25]) circle(r=t*0.48);
        translate([ t*0.42, t*0.25]) circle(r=t*0.48);
        polygon(points=[[-t*0.9,t*0.35],[t*0.9,t*0.35],[0,-t*1.05]]);
    }
}

module flor_2d(r=1.55) {
    union() {
        for (a=[0:60:300]) rotate(a) translate([0,r*1.05]) circle(r=r*0.72);
        circle(r=r*0.62);
    }
}

module grafismo_2d(txt) {
    sc = escala_txt(txt);
    union() {
        scale([sc,sc])
            text(txt,
                 size=tamanho_letras_efetivo(),
                 font=fonte,
                 halign="left",
                 valign="center",
                 spacing=espacamento_efetivo());

        if (simbolo != "Nenhum")
            translate([largura_final(txt)+2.0,0])
                scale([escala_texto, escala_texto]) {
                    if (simbolo == "Coracao") coracao_2d();
                    else if (simbolo == "Estrela") estrela_2d();
                    else if (simbolo == "Flor") flor_2d();
                }
    }
}

module argola_e_ponte_2d(txt) {
    sc = escala_txt(txt);
    union() {
        // Corpo circular da argola.
        translate([centro_argola_x,0]) circle(r=raio_exterior_argola);

        // Ponte em forma de cápsula, sobreposta ao círculo E à primeira letra.
        // A sobreposição positiva elimina qualquer intervalo entre as peças.
        hull() {
            // Este ponto começa FORA da parede interior do furo, para não o tapar.
            // Sobrepõe-se claramente ao círculo exterior da argola.
            translate([0.8, 0]) circle(r=raio_ponte);
            // Este ponto entra na zona inicial do primeiro carácter.
            translate([1.2*sc, 0]) circle(r=raio_ponte);
        }
    }
}

module base_2d_nome(txt) {
    if (len(txt) > 0) {
        difference() {
            union() {
                offset(r=contorno_base) grafismo_2d(txt);
                argola_e_ponte_2d(txt);
            }
            // Furo recortado no final: permanece aberto e funcional.
            translate([centro_argola_x,0]) circle(d=diametro_furo);
        }
    }
}

module letras_2d_nome(txt) {
    if (len(txt) > 0) grafismo_2d(txt);
}

nomes_lote = [nome_01,nome_02,nome_03,nome_04,nome_05,nome_06];
largura_celula = 85;
altura_fila = 29;

module lote_base_2d() {
    union() {
        for (i=[0:5]) {
            txt = nomes_lote[i];
            if (len(txt) > 0) {
                total_aprox = min(comprimento_maximo, largura_aprox(txt)) + 16;
                x_celula = (i % 3) * largura_celula;
                y_celula = -floor(i/3) * altura_fila;
                translate([x_celula + (largura_celula-total_aprox)/2 + 8,
                           y_celula, 0])
                    base_2d_nome(txt);
            }
        }
    }
}

module lote_letras_2d() {
    union() {
        for (i=[0:5]) {
            txt = nomes_lote[i];
            if (len(txt) > 0) {
                total_aprox = min(comprimento_maximo, largura_aprox(txt)) + 16;
                x_celula = (i % 3) * largura_celula;
                y_celula = -floor(i/3) * altura_fila;
                translate([x_celula + (largura_celula-total_aprox)/2 + 8,
                           y_celula, 0])
                    letras_2d_nome(txt);
            }
        }
    }
}

if (modo == "Individual") {
    color(cor_base)
        linear_extrude(height=espessura_base)
            base_2d_nome(nome);
    color(cor_letras)
        translate([0,0,espessura_base])
            linear_extrude(height=altura_letras)
                letras_2d_nome(nome);
} else {
    color(cor_base)
        linear_extrude(height=espessura_base)
            lote_base_2d();
    color(cor_letras)
        translate([0,0,espessura_base])
            linear_extrude(height=altura_letras)
                lote_letras_2d();
}
