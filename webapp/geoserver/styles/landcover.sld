<?xml version="1.0" encoding="UTF-8"?>
<!-- Class raster: 1 built-up, 2 cropland, 3 vegetation, 4 bare, 5 water (WorldCover colours). 0 = nodata. -->
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>landcover</Name>
    <UserStyle>
      <Title>Land cover, five classes</Title>
      <FeatureTypeStyle>
        <Rule>
          <RasterSymbolizer>
            <ColorMap type="values">
              <ColorMapEntry color="#000000" quantity="0" opacity="0" label="No data"/>
              <ColorMapEntry color="#fa0000" quantity="1" label="Built-up"/>
              <ColorMapEntry color="#f096ff" quantity="2" label="Cropland"/>
              <ColorMapEntry color="#006400" quantity="3" label="Vegetation"/>
              <ColorMapEntry color="#b4b4b4" quantity="4" label="Bare"/>
              <ColorMapEntry color="#0064c8" quantity="5" label="Water"/>
            </ColorMap>
          </RasterSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
